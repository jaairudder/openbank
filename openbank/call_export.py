"""Read dated AiRudder Openbank call exports without storing caller details."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .contact import connection_result, intention_code

COLUMNS = {"CallID", "TaskID", "CallTime", "Intention", "detail_match_status"}
LOCAL_ZONE = ZoneInfo("America/Mexico_City")
BUCKETS = {"PREVENTIVA": "Preventiva", "1PV": "1PV", "2PV": "2PV", "3PV": "3PV", "WO": "WO"}


def field(row, name):
    value = (row.get(name) or "").strip()
    return value if value and value not in ("-", "--") and len(value) <= 300 else None


def local_time(row):
    for key in ("LocalCallTime", "CallTime", "CallStartTime"):
        value = field(row, key)
        if not value:
            continue
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        return moment.astimezone(LOCAL_ZONE) if moment.tzinfo else moment
    return None


def operation_fields(row, day):
    data = {}
    bucket = (field(row, "VAR_bucket") or "").upper().replace(" ", "")
    if bucket in BUCKETS:
        data["dpd"] = BUCKETS[bucket]
    if intention_code(row.get("Intention")) == "A":
        for prefix in ("NER_new_ptp_", "NER_ptp_"):
            try:
                amount = Decimal(field(row, prefix + "amount") or "")
                due = date.fromisoformat(field(row, prefix + "date") or "")
            except (InvalidOperation, ValueError):
                continue
            if amount.is_finite() and amount > 0 and due.isoformat() >= day:
                data["export_valid_ptp"] = True
                break
    return data


def parse_call_export(reader, max_rows):
    if not COLUMNS.issubset(reader.fieldnames or ()):
        return None
    records = []
    unlinked = undialed = 0
    for index, row in enumerate(reader, 1):
        if index > max_rows:
            raise ValueError(f"La exportación supera {max_rows} filas.")
        identity = field(row, "CallID")
        if not identity:
            unlinked += 1
            continue
        if (field(row, "Result") or "").casefold() == "undialed":
            undialed += 1
            continue
        moment = local_time(row)
        if moment is None:
            unlinked += 1
            continue
        task = field(row, "TaskID")
        task_name = field(row, "TaskName") or task
        call = {"call_id": identity, "account_id": field(row, "case_id") or field(row, "CaseID"),
                "date": moment.date().isoformat(), "call_hour": moment.hour, "channel": "LLAMADA"}
        optional = {"task": task, "task_name": task_name, "campaign": field(row, "WfName") or task_name,
                    "intention": intention_code(row.get("Intention")), "contacted": connection_result(row.get("Result"))}
        call.update({key: value for key, value in optional.items() if value is not None})
        call.update(operation_fields(row, call["date"]))
        records.append(("calls", identity, call))
    note = f"Detalle de Calling. Filas sin ID o fecha: {unlinked}. Registros sin marcación: {undialed}."
    return records, [{"sheet": "Llamadas", "kind": "call_export", "rows": len(records), "note": note}]
