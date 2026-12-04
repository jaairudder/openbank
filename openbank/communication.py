"""Adapters for the daily Openbank email and SMS detail exports."""
from datetime import date

EVENT_FIELDS = ("sent", "delivered", "read", "failed", "clicked")
EMAIL_COLUMNS = {"detail_broadcast_msg_id", "report_date", "send_time", "detail_status",
                 "detail_sent", "detail_delivery", "detail_read", "detail_failed"}
SMS_COLUMNS = {"id", "local_start_time", "send_status", "sms_template_id", "click_at"}


def parse_messages(reader):
    columns = set(reader.fieldnames or [])
    if EMAIL_COLUMNS <= columns:
        channel, key = "CORREO", "detail_broadcast_msg_id"
    elif SMS_COLUMNS <= columns:
        channel, key = "SMS", "id"
    else:
        return None
    events = {}
    for row in reader:
        identifier = (row[key] or "").strip()
        if not identifier or len(identifier) > 300:
            raise ValueError("El archivo contiene un mensaje sin identificador válido.")
        if channel == "CORREO":
            moment = row["send_time"] or row["report_date"]
            outcomes = {field: int(row[column]) > 0 for field, column in (
                ("sent", "detail_sent"), ("delivered", "detail_delivery"),
                ("read", "detail_read"), ("failed", "detail_failed")) if row[column]}
        else:
            moment = row["local_start_time"]
            status = (row["send_status"] or "").strip().lower()
            outcomes = {"clicked": bool(row["click_at"] and row["click_at"] != "0")}
            if status in ("successed", "failed"):
                outcomes.update(sent=status == "successed", failed=status == "failed")
        day = date.fromisoformat(moment[:10]).isoformat()
        identity = f"{channel}:{identifier}"
        event = {"channel": channel, "date": day, **outcomes}
        events[identity] = merge_event(events.get(identity), event)
    records = [("channel_events", key, event) for key, event in events.items()]
    return records, [{"sheet": channel, "kind": "channel_events", "rows": len(records),
                     "note": "Mensajes únicos por identificador de la exportación."}]


def merge_event(previous, current):
    if previous is None:
        return current
    if previous["date"] != current["date"] or previous["channel"] != current["channel"]:
        raise ValueError("El mensaje se repite con distinta fecha o canal.")
    result = {**previous, **current}
    for field in EVENT_FIELDS:
        if field in previous and field in current:
            result[field] = previous[field] or current[field]
    return result
