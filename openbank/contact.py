"""Openbank's effective-contact rule for coded call attempts."""

EXCLUDED_INTENTIONS = {"F", "G", "S"}
MISSING_INTENTIONS = {"", "-", "--", "N/D", "N/A", "NONE", "NULL", "NAN"}


def intention_code(value):
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    if code in MISSING_INTENTIONS or len(code) > 40:
        return None
    return code


def effective_contact(row):
    code = intention_code(row.get("intention"))
    return None if code is None else code not in EXCLUDED_INTENTIONS


def connection_result(value):
    token = str(value or "").casefold().replace(" ", "").replace("_", "")
    if token in ("reached", "notreached", "unreached"):
        return token == "reached"
    return None
