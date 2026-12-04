"""Deduplicated call attempts with confirmed AiRudder Blaster provenance."""
import csv
import gzip
import re
from collections import defaultdict
from pathlib import Path

from . import store
from .call_export import field, local_time

CALL_FOLDER = "1hIfsHLrVvoWdabwVC3a6As3y5QioVjqT"
BLASTER_NAME = re.compile(r"(?:^|[_\W])blaster(?:$|[_\W])", re.I)


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS account_blaster (
        id TEXT NOT NULL, account_id TEXT NOT NULL, day TEXT NOT NULL,
        PRIMARY KEY (id, account_id, day)
    ) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS account_blaster_day ON account_blaster(day)")


def export_rows(folder, robot_ids, account_key):
    """Only an exact robot ID from the catalogue classifies an exported call."""
    attempts = set()
    for file in sorted(Path(folder).glob("Openbank_Call_Details_NER_*.csv*.gz")):
        if file.is_symlink():
            continue
        with gzip.open(file, "rt", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if field(row, "RobotID") not in robot_ids:
                    continue
                if (field(row, "Result") or "").casefold() == "undialed":
                    continue
                identity = field(row, "CallID")
                account = account_key(field(row, "case_id") or field(row, "CaseID"))
                moment = local_time(row)
                if identity and account and moment:
                    attempts.add((identity, account, moment.date().isoformat()))
    return attempts


def save(rows):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        ensure_schema(db)
        db.executemany("INSERT OR IGNORE INTO account_blaster VALUES (?,?,?)", rows)
        return db.execute("SELECT COUNT(DISTINCT id) FROM account_blaster").fetchone()[0]


def grouped_attempts(db, start, end):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_blaster'").fetchone():
        return None
    rows = db.execute("""SELECT account_id, day, COUNT(*) AS attempts
        FROM account_blaster AS attempt
        WHERE day BETWEEN ? AND ? AND NOT EXISTS (
            SELECT 1 FROM account_blaster AS other
            WHERE other.id=attempt.id AND (other.account_id<>attempt.account_id OR other.day<>attempt.day)
        ) GROUP BY account_id, day""", (start, end))
    result = defaultdict(int)
    days = []
    for row in rows:
        result[row["account_id"]] += row["attempts"]
        days.append(row["day"])
    return (result, min(days), max(days)) if days else None
