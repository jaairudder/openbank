"""Read Openbank portfolio snapshots without treating last-payment fields as transactions."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import json
import re

from openpyxl import load_workbook

from .imports import normalize, parse_value

FILENAME = re.compile(r"Openbank_(\d{8})(?:_Shot_(\d+))?(?:\s*\(\d+\))?\.xlsx", re.I)
BUCKETS = {"preventiva": "Preventiva", "1": "1PV", "2": "2PV", "3": "3PV", "wo": "WO"}
BALANCE_COLUMNS = ("saldo_adeudo_total", "saldo_total")


def parse_portfolio(filename, stream, observed=None):
    match = FILENAME.fullmatch(Path(filename).name)
    if not match:
        return None
    try:
        day = datetime.strptime(match[1], "%Y%m%d").date().isoformat()
    except ValueError:
        return None
    cut = day + (f" · Shot {int(match[2])}" if match[2] else "")
    records, sheets = [], []
    workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in workbook.worksheets:
            headers = {normalize(value): index for index, value in enumerate(next(sheet.values, ()))}
            if not {"id", "tramo"}.issubset(headers) or not any(column in headers for column in BALANCE_COLUMNS):
                sheets.append({"sheet": sheet.title, "rows": 0, "note": "Hoja auxiliar sin base de cuentas."})
                continue
            status_column = headers.get("estatus")
            balance_column = next(headers[column] for column in BALANCE_COLUMNS if column in headers)
            payment_columns = (headers.get("fecha_ultimo_pago"), headers.get("monto_ultimo_pago"))
            capture_payments = observed is not None and None not in payment_columns
            columns = [headers["id"], headers["tramo"], balance_column, status_column or 0]
            if capture_payments:
                columns.extend(payment_columns)
            last_column = max(columns)
            count = 0
            for row in sheet.iter_rows(min_row=2, max_col=last_column + 1, values_only=True):
                raw_id = row[headers["id"]]
                bucket = normalize(row[headers["tramo"]]).replace("_", "")
                if raw_id is None or not bucket:
                    continue
                account = str(raw_id).strip()
                if not account:
                    continue
                if capture_payments:
                    date_column, amount_column = payment_columns
                    try:
                        payment_day = parse_value("date", row[date_column])
                        amount = parse_value("recovered_amount", row[amount_column])
                    except ValueError:
                        payment_day, amount = None, None
                    if payment_day and payment_day <= day and amount and Decimal(amount) > 0:
                        observed.append((account, payment_day, amount))
                dpd = BUCKETS.get(bucket, bucket.upper())
                identity = json.dumps([cut, dpd, account], ensure_ascii=False, separators=(",", ":"))
                entry = {"account_id": account, "assignment_id": identity, "date": day, "cut": cut,
                         "dpd": dpd, "snapshot": True}
                status = normalize(row[status_column]) if status_column is not None else ""
                try:
                    balance = parse_value("assigned_balance", row[balance_column])
                except ValueError:
                    balance = None
                if balance is not None:
                    entry["snapshot_balance"] = balance
                records.append(("assignments", identity, entry))
                if status == "pagado":
                    records.append(("regularizations", identity, {"account_id": account, "date": day, "cut": cut,
                        "dpd": dpd, "snapshot": True, "regularization_id": identity}))
                count += 1
            sheets.append({"sheet": sheet.title, "rows": count, "kind": "assignments",
                           "note": "Base de cuentas y estatus PAGADO cuando está informado."})
    finally:
        workbook.close()
    return (records, sheets) if records else None
