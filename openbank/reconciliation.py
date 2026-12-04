"""Import official bank payments and promise outcomes as separate ledgers."""
import csv
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from io import TextIOWrapper
from pathlib import Path

from openpyxl import load_workbook

from . import store
from .imports import ImportError, normalize, parse_value
from .report import REPORT_CUTS, ratio

PAYMENT_FIELDS = ("id_pago", "id_cuenta", "fecha_pago", "monto", "moneda", "estado_pago")
PROMISE_FIELDS = ("id_promesa", "id_cuenta", "fecha_prometida", "monto_prometido", "moneda", "estado_promesa")
PAYMENT_STATES = {"pendiente": 0, "conciliado": 1, "revertido": 2, "anulado": 2}
ALIASES = {
    "payment_id": "id_pago", "id_transaccion": "id_pago", "transaction_id": "id_pago",
    "account_id": "id_cuenta", "cuenta_id": "id_cuenta", "case_id": "id_cuenta",
    "promise_id": "id_promesa", "payment_date": "fecha_pago", "recovered_amount": "monto",
    "currency": "moneda", "payment_status": "estado_pago", "promise_status": "estado_promesa",
    "promised_amount": "monto_prometido", "due_date": "fecha_prometida",
}


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS bank_payments (
        id TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL, amount TEXT NOT NULL,
        currency TEXT NOT NULL, state INTEGER NOT NULL, promise TEXT, cut TEXT, dpd TEXT, channel TEXT
    ) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS bank_promises (
        id TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL, amount TEXT NOT NULL,
        currency TEXT NOT NULL, state TEXT NOT NULL, opened TEXT, decided TEXT, cut TEXT, dpd TEXT
    ) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS bank_payments_promise ON bank_payments(promise)")


def parse_table(name, rows, expected=None):
    header = [ALIASES.get(normalize(x), normalize(x)) for x in next(rows, ())]
    payment = expected == "payments" if expected else "id_pago" in header
    required = PAYMENT_FIELDS if payment else PROMISE_FIELDS
    missing = set(required) - set(header)
    if missing:
        raise ImportError(f"{name}: faltan columnas: {', '.join(sorted(missing))}.")
    fields = set(required) | {"id_promesa", "corte", "tramo_mora", "canal", "fecha_promesa", "fecha_resultado"}
    selected = [(i, key) for i, key in enumerate(header) if key in fields]
    if len({key for _, key in selected}) != len(selected):
        raise ImportError(f"{name}: hay columnas equivalentes repetidas.")
    for line, row in enumerate(rows, 2):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        values = {key: row[i] if i < len(row) else None for i, key in selected}
        try:
            if any(values[key] is None or str(values[key]).strip() == "" for key in required):
                raise ValueError("completa todos los campos obligatorios")
            identifier = parse_value("id", values[required[0]])
            account = parse_value("id", values["id_cuenta"])
            if account and re.fullmatch(r"[0-9]+\.0+", account):
                account = account.split(".", 1)[0]
            day = parse_value("date", values[required[2]])
            amount = parse_value("recovered_amount", values[required[3]])
            currency = parse_value("currency", values["moneda"])
            if not all((identifier, account, day, amount, currency)) or Decimal(amount) <= 0:
                raise ValueError("el identificador, la cuenta, la fecha y el importe positivo son obligatorios")
            cut = parse_value("cut", values.get("corte"))
            dpd = parse_value("dpd", values.get("tramo_mora"))
            if payment:
                state = PAYMENT_STATES.get(normalize(values["estado_pago"]))
                if state is None:
                    raise ValueError("estado_pago debe ser conciliado, pendiente o revertido")
                yield "bank_payments", (identifier, account, day, amount, currency, state,
                    parse_value("id", values.get("id_promesa")), cut, dpd, parse_value("channel", values.get("canal")))
            else:
                state = parse_value("status", values["estado_promesa"])
                opened = parse_value("date", values.get("fecha_promesa"))
                decided = parse_value("date", values.get("fecha_resultado"))
                if not state or (opened and opened > day) or (decided and opened and decided < opened):
                    raise ValueError("revisa el estado y las fechas de la promesa")
                yield "bank_promises", (identifier, account, day, amount, currency, state, opened, decided, cut, dpd)
        except ValueError as exc:
            raise ImportError(f"{name}, fila {line}: {exc}.") from exc


def read_file(filename, stream):
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".xlsx":
            workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
            try:
                records = []
                for sheet in workbook.worksheets:
                    kind = {"pagos": "payments", "pagos_conciliados": "payments", "promesas": "promises"}.get(normalize(sheet.title))
                    if kind:
                        records.extend(parse_table(sheet.title, iter(sheet.values), kind))
                return records
            finally:
                workbook.close()
        if suffix == ".csv":
            content = TextIOWrapper(stream, encoding="utf-8-sig", newline="")
            try:
                try:
                    dialect = csv.Sniffer().sniff(content.read(8192), delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                content.seek(0)
                return list(parse_table(filename, csv.reader(content, dialect)))
            finally:
                content.detach()
        raise ImportError("Selecciona un archivo CSV o Excel.")
    except ImportError:
        raise
    except Exception as exc:
        raise ImportError("No se pudo leer el archivo. Revisa el formato y las hojas Pagos y Promesas.") from exc


def persist(filename, records):
    if not records:
        raise ImportError("El archivo no contiene filas de Pagos o Promesas.")
    changed = 0
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        ensure_schema(db)
        for table, row in records:
            previous = db.execute(f"SELECT * FROM {table} WHERE id=?", (row[0],)).fetchone()
            if previous:
                old = tuple(previous)
                if old[:5] != row[:5]:
                    raise ImportError(f"{row[0]} ya existe con una cuenta, fecha, importe o moneda diferente.")
                if table == "bank_payments":
                    if any(a and b and a != b for a, b in zip(old[6:], row[6:])):
                        raise ImportError(f"{row[0]} tiene vínculos o dimensiones en conflicto.")
                    row = (*row[:5], max(old[5], row[5]), *(b or a for a, b in zip(old[6:], row[6:])))
                else:
                    if old[5] != row[5] and old[5] != "pending":
                        if row[5] == "pending" or old[7] and row[7] and row[7] < old[7]:
                            row = old
                        elif not row[7] or old[7] and row[7] <= old[7]:
                            raise ImportError(f"{row[0]} tiene dos resultados distintos. Indica una fecha_resultado posterior.")
                    if any(a and b and a != b for a, b in zip((old[6], *old[8:]), (row[6], *row[8:]))):
                        raise ImportError(f"{row[0]} tiene una fecha de emisión o dimensiones en conflicto.")
                    decided = max((value for value in (old[7], row[7]) if value), default=None)
                    row = (*row[:6], row[6] or old[6], decided, row[8] or old[8], row[9] or old[9])
                if row == old:
                    continue
            db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?)", row)
            changed += 1
        mismatch = db.execute("""SELECT 1 FROM bank_payments p JOIN bank_promises q ON q.id=p.promise
            WHERE p.account<>q.account OR p.currency<>q.currency LIMIT 1""").fetchone()
        if mismatch:
            raise ImportError("Hay un pago vinculado a una promesa de otra cuenta o moneda.")
        detail = "Pagos y resultados conciliados guardados por identificador." if changed else "Los identificadores y estados ya estaban registrados."
        return store.log(db, "reconciliacion", filename, "ok" if changed else "duplicate", detail, changed)


def cut_accounts(db, cut, report):
    snapshot = REPORT_CUTS.get(cut) if report == "Openbank_Report (13).xlsx" else None
    if snapshot:
        buckets = defaultdict(set)
        for row in db.execute("""SELECT json_extract(payload,'$.account_id') AS account,
            json_extract(payload,'$.dpd') AS bucket FROM records
            WHERE kind='assignments' AND source='drive' AND json_extract(payload,'$.cut')=?""", (snapshot,)):
            buckets[row["account"]].add(row["bucket"])
        return {account: next(iter(values)) if len(values) == 1 else None for account, values in buckets.items()}

    return {}


def summary(db, cut=None, dpd=None, channel=None, start=None, end=None, report=None,
            detail_offset=None, account_search=""):
    detail = {"accounts": [], "total": 0, "offset": 0, "limit": 50}
    details = {} if detail_offset is None else {"detail": detail}
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bank_payments'").fetchone()
    if not exists:
        return {"metrics": {}, "daily": [], "pending": 0, **details}
    accounts = cut_accounts(db, cut, report)

    def in_scope(row):
        return ((not cut or normalize(row["cut"]) == normalize(cut) or not row["cut"] and row["account"] in accounts)
                and (not dpd or normalize(row["dpd"] or accounts.get(row["account"])).replace("_", "") ==
                     normalize(dpd).replace("_", "")))

    dates = (start or date.min.isoformat(), end or date.max.isoformat())
    settled = [row for row in db.execute("SELECT * FROM bank_payments WHERE state IN (1, 2) AND day BETWEEN ? AND ?", dates)
               if in_scope(row) and (not channel or normalize(row["channel"]) == normalize(channel))]
    cash = [row for row in settled if row["state"] == 1]
    promises = [] if channel else [row for row in db.execute(
        "SELECT * FROM bank_promises WHERE day BETWEEN ? AND ?", dates) if in_scope(row)]
    by_day = defaultdict(Decimal)
    amounts = defaultdict(Decimal)
    daily_counts = Counter()
    for row in cash:
        amounts[row["currency"]] += Decimal(row["amount"])
        by_day[row["day"]] += Decimal(row["amount"])
        daily_counts[row["day"]] += 1
    metrics = {}
    if settled:
        metrics["payments_count"] = len(cash)
    if not cash and len({row["currency"] for row in settled}) == 1:
        metrics.update(recovered=0, currencies={"recovered": settled[0]["currency"]})
    if len(amounts) == 1:
        currency, total = next(iter(amounts.items()))
        metrics.update(recovered=float(total), ticket=float(total / len(cash)),
                       currencies={"recovered": currency, "ticket": currency})
    outcomes = Counter()
    promise_details = defaultdict(list)
    for row in promises:
        linked_amount = Decimal(0)
        if row["opened"]:
            linked_amount = sum(Decimal(payment["amount"]) for payment in db.execute(
                """SELECT amount FROM bank_payments WHERE promise=? AND state=1 AND account=?
                AND currency=? AND day BETWEEN ? AND ?""",
                (row["id"], row["account"], row["currency"], row["opened"], row["day"])))
        paid = linked_amount >= Decimal(row["amount"])
        state = row["state"]
        if state == "broken" and paid:
            state = "pending"
        elif paid:
            state = "fulfilled"
        outcomes[state] += 1
        if detail_offset is not None:
            promise_details[row["account"]].append({
                "id": row["id"], "due": row["day"], "amount": float(Decimal(row["amount"])),
                "currency": row["currency"], "status": state,
            })
    fulfilled, broken = outcomes["fulfilled"], outcomes["broken"]
    if fulfilled or broken:
        metrics.update(fulfilled=fulfilled, broken=broken, fulfillment_rate=ratio(fulfilled, fulfilled + broken))
    if detail_offset is not None:
        payment_details = defaultdict(list)
        for row in cash:
            payment_details[row["account"]].append({
                "id": row["id"], "date": row["day"], "amount": float(Decimal(row["amount"])),
                "currency": row["currency"], "promise_id": row["promise"],
            })
        search = account_search.strip().casefold()
        matching = sorted(account for account in payment_details.keys() | promise_details.keys()
                          if search in account.casefold())
        selected = matching[detail_offset:detail_offset + detail["limit"]]
        detail.update(total=len(matching), offset=detail_offset, accounts=[
            {"account": account, "payments": sorted(payment_details[account], key=lambda item: (item["date"], item["id"])),
             "promises": sorted(promise_details[account], key=lambda item: (item["due"], item["id"]))}
            for account in selected])
    daily = [{"label": day, "recovered": float(value), "payments_count": daily_counts[day],
              "currencies": metrics["currencies"]} for day, value in sorted(by_day.items())] if len(amounts) == 1 else []
    return {"metrics": metrics, "daily": daily, "pending": outcomes["pending"], "mixed_currency": len(amounts) > 1, **details}
