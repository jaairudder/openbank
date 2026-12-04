"""Capture the scope of Openbank campaign lists and aggregate reports."""
from datetime import date
import json
from pathlib import Path

from openpyxl import load_workbook

from .imports import ImportError, normalize
from .portfolio import FILENAME


DETAILS = {
    "quita": "Lista de Quita registrada. El conteo corresponde a cuentas únicas de la lista.",
    "welcome": "Lista de Welcome Call registrada. El conteo corresponde a cuentas únicas de la lista.",
    "degradation": "Resumen de degradación registrado. El conteo corresponde a filas de resumen.",
    "dispatch": "Documento de despacho registrado en el histórico.",
}

def parse_dispatch(stream):
    try:
        data = json.load(stream)
        if not isinstance(data, dict) or not isinstance(data.get("executionId"), str) or not data["executionId"].strip():
            raise ValueError
        day = date.fromisoformat(data["processingDate"]).isoformat()
        summary = data.get("summary")
        result = {"date": day}
        if isinstance(summary, dict) and data.get("route") in ("main", "broken_promise", "ptp_today"):
            if data.get("status") not in ("accepted", "rejected"):
                raise ValueError
            kind = "Resultado de ruta"
            result.update(route=data["route"], status=data["status"])
            counts = {key: summary[key] for key in ("expected", "accepted", "duplicates", "errorCount")}
        elif data.get("state") == "reserved_before_api" and isinstance(data.get("counts"), dict):
            kind = "Reserva de rutas"
            result["status"] = data["state"]
            counts = {"plannedRoutes": data["plannedRoutes"]}
            counts.update({key: data["counts"][key] for key in ("main", "broken", "ptpToday") if key in data["counts"]})
        else:
            raise ValueError
        if any(type(value) is not int or value < 0 for value in counts.values()):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ImportError("El JSON no corresponde a un despacho compatible de Openbank.") from exc
    result.update(counts)
    return 1, [{"sheet": kind, "kind": "dispatch", "rows": 1, "dispatch": result,
                "note": "Control de ejecución de campaña."}], DETAILS["dispatch"]


def parse_auxiliary(filename, stream):
    if Path(filename).suffix.lower() == ".json":
        return parse_dispatch(stream)
    name = Path(filename).stem.lower()
    if name.startswith("quita_"):
        kind, sheet_name, signature = "quita", "campana_quitas_ai_rudder", {"cardarrid", "tramo", "pago_quita"}
        identity = "cardarrid"
    elif name.startswith("welcome call ai rudder "):
        kind, sheet_name, signature = "welcome", "welcome_call", {"id", "tramo", "tipo_producto_tarjeta_1"}
        identity = "id"
    elif FILENAME.fullmatch(filename):
        kind = "degradation"
    else:
        return None

    sheets, accounts = [], set()
    workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in workbook.worksheets:
            title = normalize(sheet.title)
            if kind == "degradation":
                if not title.startswith("resumen_degradacion_shot_"):
                    continue
                count = sum(any(value is not None for value in values) for values in sheet.values)
                note = "Filas con datos en el resumen agregado."
            else:
                if title != sheet_name:
                    continue
                headers = {normalize(value): index for index, value in enumerate(next(sheet.values, ()))}
                if not signature.issubset(headers):
                    continue
                column = headers[identity] + 1
                ids = {str(row[0]).strip() for row in sheet.iter_rows(min_row=2, min_col=column, max_col=column, values_only=True)
                       if row[0] is not None and str(row[0]).strip()}
                accounts.update(ids)
                count = len(ids)
                note = "Cuentas únicas incluidas en la lista de campaña."
            if count:
                sheets.append({"sheet": sheet.title, "kind": kind, "rows": count, "note": note})
    finally:
        workbook.close()

    if not sheets:
        return None
    total = sum(sheet["rows"] for sheet in sheets) if kind == "degradation" else len(accounts)
    return total, sheets, DETAILS[kind]
