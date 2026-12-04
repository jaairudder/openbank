"""Adapter for the published Openbank workbook and its distinct grains."""
from collections import defaultdict
from datetime import datetime

from openpyxl import load_workbook

from .imports import ImportError, normalize

REPORT_CUTS = {
    "Corte 1": "2026-08-31",
    "Corte 2": "2026-11-04 · Shot 2",
    "Corte 3": "2026-12-01 · Shot 3",
    "Corte 4": "2026-12-01 · Shot 4",
}

SHEET_USE = {
    "Resumen": "Seguimiento Welcome Call y contraste de totales.",
    "Costos de canales": "Contexto de la operación y actividad por canal.",
    "Comparación": "Contraste de indicadores y alcance de cohortes.",
    "Operación diaria": "Evolución diaria por tramo y actividad por canal.",
    "_Call Cache v2": "Caché acumulada por cuenta. Se solapa con la operación diaria.",
    "_Shot 1 Call Cache v2": "Caché del Corte 1. Se solapa con los resultados publicados.",
    "_Daily Cache v2": "Caché por día y cuenta, sin tramo ni corte. La vista diaria usa la cartera publicada.",
    "Fuentes": "Saldos, conteos por corte y tramo, y reglas de calidad.",
    "Atribución de pagos": "Asociación observada de PAGADO dentro de tres días.",
    "_Refresh Log": "Histórico de actualizaciones del archivo de origen.",
}


def number(value):
    return value if type(value) in (int, float) else None


def as_date(value):
    return value.date().isoformat() if isinstance(value, datetime) else None


def as_timestamp(value):
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else None


def ratio(a, b):
    return a / b if a is not None and b else None


def summed(rows, key):
    if rows and all(row.get(key) is not None for row in rows):
        return sum(row[key] for row in rows)
    return None


def parse_report(stream):
    """Return None for ordinary spreadsheets, or a validated historical snapshot."""
    try:
        workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    except Exception as exc:
        raise ImportError("No se pudo abrir el archivo XLSX.") from exc
    try:
        if not {"Resumen", "Comparación", "Fuentes"}.issubset(workbook.sheetnames):
            return None
        tables, audit = {}, []
        for sheet in workbook.worksheets:
            if sheet.title in ("Fuentes", "Resumen", "Operación diaria", "Atribución de pagos", "_Refresh Log"):
                rows = list(sheet.values)
                length = sum(any(value is not None for value in row) for row in rows)
                tables[sheet.title] = rows
            else:
                length = sum(any(value is not None for value in row) for row in sheet.values)
            audit.append({"sheet": sheet.title, "kind": "report", "rows": length,
                          "note": SHEET_USE.get(sheet.title, "Hoja revisada sin datos reconocidos.")})
        source, totals, daily, activity, linked, welcome, history = [], {}, [], [], [], [], []
        for row in tables["Fuentes"]:
            if not isinstance(row[0], str) or not row[0].startswith("Corte ") or not row[0][6:].isdigit():
                continue
            if not row[1] or len(row) < 12:
                continue
            fields = ("assigned", "worked", "contacted", "valid_ptp", "regularized", "assigned_balance", "regularized_balance")
            record = dict(zip(fields, map(number, row[2:9])))
            if row[6] == 84 and isinstance(row[11], str) and row[11].startswith("85 de"):
                record["note"] = "La nota menciona 85. La tabla numérica y el total del corte usan 84."
            source.append(dict(record, cut=row[0], dpd=row[1]))
        summary_mapping = {
            "cuentas_en_cartera": "assigned", "cuentas_gestionadas": "worked",
            "cuentas_contactadas": "contacted", "cuentas_con_ptp_valido": "valid_ptp",
            "cuentas_regularizadas_proxy": "regularized", "saldo_regularizado_mxn": "regularized_balance",
        }
        for row in tables["Resumen"]:
            key = summary_mapping.get(normalize(row[0]))
            if key:
                for index, value in enumerate(row[1:5], 1):
                    totals.setdefault(f"Corte {index}", {})[key] = number(value)
            elif isinstance(row[0], str) and any(normalize(row[0]).startswith(word) for word in
                    ("clientes", "creditos", "pago_estimado")):
                if number(row[1]) is not None:
                    welcome.append({"label": row[0], "value": row[1],
                                    "format": "money" if "MXN" in row[0] else "integer"})
                if isinstance(row[5], str) and number(row[6]) is not None:
                    welcome.append({"label": row[5], "value": row[6],
                                    "format": "rate" if row[5].startswith("Tasa") else "integer"})
        for row in tables.get("Operación diaria", []):
            day = as_date(row[0])
            if day and isinstance(row[1], str):
                if row[1].upper() in ("SMS", "CORREO", "EMAIL"):
                    activity.append({"date": day, "channel": "CORREO" if row[1].upper() == "EMAIL" else row[1].upper(),
                                     "sent": number(row[3]), "delivered": number(row[4]),
                                     "read": number(row[5]), "failed": number(row[7])})
                elif number(row[2]) is not None:
                    daily.append({"date": day, "channel": "LLAMADA", "dpd": row[1], "attempts": row[2],
                                  "worked": number(row[3]), "contacted": number(row[4]), "valid_ptp": number(row[6])})
        for row in tables.get("Atribución de pagos", []):
            if row[0] in ("LLAMADA", "SMS", "CORREO") and number(row[1]) is not None:
                linked.append({"channel": row[0], "exposed": row[1], "connected": number(row[2]),
                               "observed": number(row[3]), "rate": number(row[4]), "link": row[7]})
        for row in tables.get("_Refresh Log", [])[1:]:
            if as_timestamp(row[0]) and row[2]:
                history.append({"started": as_timestamp(row[0]), "finished": as_timestamp(row[1]),
                                "status": str(row[2]), "file": row[3]})
        if not source or not totals:
            raise ImportError("No se encontraron los cortes y tramos en Fuentes y Resumen.")
        return {"cohorts": source, "totals": totals, "daily": daily, "activity": activity,
                "attribution": linked, "welcome": welcome, "history": history, "sheets": audit}
    finally:
        workbook.close()


def cut_metrics(rows, snapshot, cut, dpd):
    fields = ("assigned", "worked", "contacted", "valid_ptp", "regularized", "assigned_balance", "regularized_balance")
    result = {field: summed(rows, field) for field in fields}
    if rows and not dpd:
        result.update(snapshot["totals"].get(cut, {}))
    result.update(coverage=ratio(result["worked"], result["assigned"]),
                  contact_rate=ratio(result["contacted"], result["worked"]),
                  ptp_rate=ratio(result["valid_ptp"], result["contacted"]),
                  regularization_rate=ratio(result["regularized"], result["assigned"]),
                  regularized_ratio=ratio(result["regularized_balance"], result["assigned_balance"]))
    return result


def filter_report(snapshot, filters):
    cohorts = snapshot["cohorts"]
    cuts = list(dict.fromkeys(row["cut"] for row in cohorts))
    dpds = list(dict.fromkeys(row["dpd"] for row in cohorts))
    cut = filters.get("cut") or cuts[-1]
    dpd, channel = filters.get("dpd"), filters.get("channel")
    dates = sorted({row["date"] for row in snapshot["daily"] + snapshot["activity"]})
    restrict_dates = filters.get("start") or filters.get("end")
    subset = [row for row in cohorts if row["cut"] == cut and (not dpd or row["dpd"] == dpd)]
    by_cut = []
    by_dpd = []
    if not (restrict_dates or channel):
        for label in cuts:
            rows = [row for row in cohorts if row["cut"] == label and (not dpd or row["dpd"] == dpd)]
            by_cut.append({"label": label, **cut_metrics(rows, snapshot, label, dpd)})
        by_dpd = [{"label": row["dpd"], **cut_metrics([row], snapshot, cut, row["dpd"])} for row in subset]
    metric = cut_metrics(subset, snapshot, cut, dpd) if by_cut else {}

    def date_match(row):
        return filters.get("start", "0001-01-01") <= row["date"] <= filters.get("end", "9999-12-31")

    daily_groups = defaultdict(list)
    if not channel or channel == "LLAMADA":
        for row in snapshot["daily"]:
            if (not dpd or row["dpd"] == dpd) and date_match(row):
                daily_groups[row["date"]].append(row)
    daily = [{"label": day, **{key: summed(group, key) for key in ("attempts", "worked", "contacted", "valid_ptp")}}
             for day, group in sorted(daily_groups.items())]
    activity = [row for row in snapshot["activity"] if not dpd and date_match(row) and
                (not channel or row["channel"] == channel)]
    attribution = [row for row in snapshot["attribution"] if not (dpd or restrict_dates) and
                   (not channel or row["channel"] == channel)]
    channels = sorted({row["channel"] for row in snapshot["attribution"] + snapshot["activity"] + snapshot["daily"]})
    return {
        "mode": "report", "metrics": metric, "currency": "MXN", "effective_cut": cut,
        "options": {"cut": cuts, "dpd": dpds, "channel": channels, "campaign": [], "portfolio": [],
                    "date_min": dates[0] if dates else None, "date_max": dates[-1] if dates else None},
        "by_cut": by_cut, "by_dpd": by_dpd, "daily": daily, "activity": activity, "attribution": attribution,
        "welcome": snapshot["welcome"] if not (restrict_dates or dpd or channel) else [],
        "notes": [row["note"] for row in subset if "note" in row] if by_cut else [],
    }
