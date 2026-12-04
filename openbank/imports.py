"""Read and validate tabular inputs without reading calculated workbook expressions."""
import csv
import math
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from gzip import GzipFile
from io import TextIOWrapper
from pathlib import Path

from openpyxl import load_workbook

from .call_export import parse_call_export
from .contact import intention_code
from .communication import parse_messages

MAX_ROWS = 150_000
DIMENSIONS = ("cut", "campaign", "portfolio", "dpd", "channel")
SCHEMAS = {
    "assignments": ("assignment_id", "assigned_balance"),
    "calls": ("call_id", "contacted", "rpc", "nonpayment_reason", "is_welcome", "welcome_completed", "call_hour", "intention"),
    "promises": ("promise_id", "promised_amount", "valid", "status"),
    "payments": ("payment_id", "recovered_amount"),
    "messages": ("message_id",),
    "regularizations": ("regularization_id", "regularized_balance"),
}
SHEETS = {
    "assignments": "asignaciones", "calls": "llamadas", "promises": "promesas",
    "payments": "pagos", "regularizations": "regularizaciones", "messages": "mensajes",
}
ALIASES = {
    "cuenta_id": "account_id", "id_cuenta": "account_id", "fecha": "date",
    "corte": "cut", "campana": "campaign", "cartera": "portfolio", "tramo_mora": "dpd",
    "canal": "channel", "moneda": "currency",
    "id_asignacion": "assignment_id", "saldo_asignado": "assigned_balance",
    "id_llamada": "call_id", "contactada": "contacted", "motivo_no_pago": "nonpayment_reason",
    "hora_llamada": "call_hour",
    "intencion": "intention",
    "id_mensaje": "message_id",
    "es_welcome_call": "is_welcome", "welcome_completada": "welcome_completed",
    "id_promesa": "promise_id", "monto_prometido": "promised_amount", "valida": "valid",
    "estado": "status", "id_pago": "payment_id", "monto_recuperado": "recovered_amount",
    "id_regularizacion": "regularization_id", "saldo_regularizado": "regularized_balance",
}
AMOUNTS = {"assigned_balance", "promised_amount", "recovered_amount", "regularized_balance"}
FLAGS = {"contacted", "rpc", "is_welcome", "welcome_completed", "valid"}
COMMON = ("account_id", "date", *DIMENSIONS, "currency")


class ImportError(ValueError):
    pass


def normalize(value):
    value = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    value = "".join(character for character in value if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]+", "_", value).strip("_")


def parse_value(field, value):
    if value is None or str(value).strip() in ("", "N/D"):
        return None
    if field == "intention":
        return intention_code(value)
    if field == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            raise ValueError("usa una fecha de Excel o AAAA-MM-DD")
        return date.fromisoformat(value).isoformat()
    if field in FLAGS:
        word = normalize(str(value))
        if word in ("si", "true", "1"):
            return True
        if word in ("no", "false", "0"):
            return False
        raise ValueError("usa sí/no, 1/0 o true/false")
    if field == "call_hour":
        if not re.fullmatch(r"[0-9]{1,2}", str(value).strip()) or not 0 <= int(value) <= 23:
            raise ValueError("usa una hora local entera de 0 a 23")
        return int(value)
    if field in AMOUNTS:
        try:
            amount = Decimal(str(value).strip())
            if not amount.is_finite() or amount < 0 or not math.isfinite(float(amount)):
                raise ValueError
        except (InvalidOperation, ValueError, OverflowError):
            raise ValueError("usa un importe no negativo, con punto decimal y sin separador de miles")
        return format(amount.normalize(), "f")
    if field == "status":
        value = normalize(value)
        statuses = {"cumplida": "fulfilled", "incumplida": "broken", "pendiente": "pending",
                    "fulfilled": "fulfilled", "broken": "broken", "pending": "pending"}
        if value not in statuses:
            raise ValueError("usa cumplida, incumplida o pendiente")
        return statuses[value]
    value = str(value).strip()
    if field == "currency":
        value = value.upper()
        if not re.fullmatch("[A-Z]{3}", value):
            raise ValueError("usa un código de tres letras, por ejemplo MXN")
    if len(value) > 300:
        raise ValueError("contiene más de 300 caracteres")
    return value


def read_table(name, rows):
    expected = next((kind for kind, spanish in SHEETS.items() if normalize(name) in (kind, spanish)), None)
    kind = expected
    for index, values in enumerate(rows, 1):
        if index > 25:
            break
        headers = [ALIASES.get(normalize(value), normalize(value)) for value in values]
        candidates = [key for key, fields in SCHEMAS.items() if fields[0] in headers]
        if len(candidates) > 1:
            raise ImportError(f"{name}, fila {index} tiene identificadores de varias tablas")
        if candidates and (expected is None or expected == candidates[0]):
            kind = candidates[0]
            if "account_id" in headers:
                break
    else:
        candidates = []
    if not candidates or index > 25 or "account_id" not in headers or kind != candidates[0]:
        if expected:
            raise ImportError(f"{name} requiere {SCHEMAS[expected][0]} y account_id en el encabezado")
        return None, []
    schema = set(COMMON + SCHEMAS[kind])
    selected = [(offset, field) for offset, field in enumerate(headers) if field in schema]
    if len({field for _, field in selected}) != len(selected):
        raise ImportError(f"{name} tiene columnas equivalentes repetidas")
    records = []
    for row_number, values in enumerate(rows, index + 1):
        if row_number > MAX_ROWS + 25:
            raise ImportError(f"{name} supera {MAX_ROWS} filas")
        if all(value is None or str(value).strip() == "" for value in values):
            continue
        record = {}
        for offset, field in selected:
            try:
                record[field] = parse_value(field, values[offset] if offset < len(values) else None)
            except ValueError as exc:
                raise ImportError(f"{name}, fila {row_number}, {field}: {exc}") from exc
        identity = SCHEMAS[kind][0]
        if not record.get("account_id") or not record.get(identity):
            raise ImportError(f"{name}, fila {row_number} requiere account_id y {identity}")
        if kind == "messages" and normalize(record.get("channel")) not in ("sms", "blaster"):
            raise ImportError(f"{name}, fila {row_number} requiere canal SMS o Blaster")
        if record.get("rpc") is True and record.get("contacted") is False:
            raise ImportError(f"{name}, fila {row_number} reporta RPC con contacto negativo")
        if record.get("welcome_completed") is True and record.get("is_welcome") is not True:
            raise ImportError(f"{name}, fila {row_number} requiere es_welcome_call para el resultado Welcome")
        records.append((kind, record[identity], {key: value for key, value in record.items() if value is not None}))
    return kind, records


def parse_file(filename, stream):
    suffix = Path(filename).suffix.lower()
    workbook = None
    content = None
    compressed = None
    try:
        if suffix == ".xlsx":
            workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
            tables = [(sheet.title, sheet.iter_rows(values_only=True)) for sheet in workbook.worksheets]
        elif suffix in (".csv", ".gz"):
            if suffix == ".gz":
                compressed = GzipFile(fileobj=stream, mode="rb")
            content = TextIOWrapper(compressed if compressed is not None else stream, encoding="utf-8-sig", newline="")
            dictionary = csv.DictReader(content)
            try:
                communications = parse_messages(dictionary)
            except ValueError as exc:
                raise ImportError("No se pudieron validar los eventos de correo o SMS del archivo.") from exc
            if communications is not None:
                if len(communications[0]) > MAX_ROWS:
                    raise ImportError(f"El archivo supera {MAX_ROWS} registros.")
                return communications
            try:
                call_export = parse_call_export(dictionary, MAX_ROWS)
            except ValueError as exc:
                raise ImportError(str(exc)) from exc
            if call_export is not None:
                return call_export
            content.seek(0)
            try:
                dialect = csv.Sniffer().sniff(content.read(8192), delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            content.seek(0)
            tables = [(Path(filename).stem, csv.reader(content, dialect))]
        else:
            raise ImportError("Selecciona un archivo .xlsx, .csv o .csv.gz.")
        records, report = [], []
        for name, rows in tables:
            kind, parsed = read_table(name, iter(rows))
            report.append({"sheet": name, "kind": kind, "rows": len(parsed)})
            records.extend(parsed)
            if len(records) > MAX_ROWS:
                raise ImportError(f"El archivo supera {MAX_ROWS} registros.")
        if not records:
            names = ", ".join(item["sheet"] for item in report)
            raise ImportError(f"Sin registros compatibles. Hojas revisadas: {names}. Consulta el formato en Importación.")
        return records, report
    except ImportError:
        raise
    except Exception as exc:
        raise ImportError("El archivo no se pudo leer. Verifica su formato y que no esté protegido.") from exc
    finally:
        if workbook is not None:
            workbook.close()
        if content is not None:
            content.detach()
        if compressed is not None:
            compressed.close()
