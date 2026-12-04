"""Account-level SMS from AiRudder. Drive exports only identify workflows."""
import csv
import gzip
import json
import fcntl
import logging
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from threading import Lock, Thread, local
from time import sleep
from typing import Optional

import requests
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import blaster, calling, payment_observations, store
from .report import REPORT_CUTS

router = APIRouter(prefix="/api/v1/sms")
logger = logging.getLogger(__name__)
SMS_FOLDER = "14PQwIOyHdd3BcY0sRjQfv2mEuysP2bR8"
PAGE_SIZE = 50
LOCK = Lock()
STATE = {"status": "idle", "total": 0, "done": 0, "errors": 0, "messages": 0}
SESSIONS = local()
COHORTS = {}


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS account_sms (
        id TEXT PRIMARY KEY, account_id TEXT NOT NULL, day TEXT NOT NULL
    ) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS account_sms_day ON account_sms(day)")


def account_key(value):
    value = calling.value_id(value)
    if value and re.fullmatch(r"[0-9]+\.0+", value):
        return value.split(".", 1)[0]
    return value


def workflow_inventory(folder):
    workflows = {}
    for file in sorted(folder.glob("Openbank_SMS_Details_*.csv*.gz"), reverse=True):
        if file.is_symlink():
            continue
        day = re.search(r"\d{4}-\d{2}-\d{2}", file.name)
        with gzip.open(file, "rt", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                workflow = calling.value_id(row.get("wf_uuid"))
                if workflow:
                    workflows.setdefault(workflow, day[0] if day else "")
    # Start with the workflows covering the latest published report.
    return sorted(workflows, key=lambda key: (
        "2026-11-06" <= workflows[key] <= "2026-11-30", workflows[key]), reverse=True)


def sms_rows(session, workflow):
    observed = {}
    seen = set()
    offset = 0
    page = 1
    while True:
        for attempt in range(3):
            try:
                data = calling.call_api(session, "GET", "/workflow/smslist",
                                        params={"workflow_id": workflow, "page": page, "page_size": PAGE_SIZE})
                break
            except calling.CallingError:
                if attempt == 2:
                    raise
                sleep(1 + attempt)
        rows = data.get("records")
        if not isinstance(rows, list):
            raise calling.CallingError("AiRudder no devolvió la lista de SMS.")
        if not rows:
            if type(data.get("total_count")) is int and offset < data["total_count"]:
                raise calling.CallingError("AiRudder terminó la lista de SMS antes del total indicado.")
            return observed
        page_ids = set()
        for entry in rows:
            message = entry.get("sms") or {}
            identifier = calling.value_id(message.get("sms_uuid"))
            if not identifier:
                continue
            page_ids.add(identifier)
            if message.get("send_status") != "successed":
                continue
            account = account_key((entry.get("callee") or {}).get("case_id"))
            moment = calling.call_datetime(message.get("submit_time"))
            if not account or not moment or moment.tzinfo is None:
                continue
            value = (account, moment.astimezone(calling.TIMEZONE).date().isoformat())
            if identifier in observed and observed[identifier] != value:
                raise calling.CallingError("Un SMS tiene cuentas o fechas en conflicto.")
            observed[identifier] = value
        if not page_ids - seen:
            raise calling.CallingError("AiRudder repitió una página de SMS.")
        seen.update(page_ids)
        offset += len(rows)
        if type(data.get("total_count")) is int and offset >= data["total_count"]:
            return observed
        if data.get("total_count") is None and len(rows) < PAGE_SIZE:
            return observed
        page += 1


def sync_workflow(workflow, credentials, sessions):
    if not hasattr(SESSIONS, "session"):
        SESSIONS.session = requests.Session()
        sessions.append(SESSIONS.session)
        calling.authorized_session(SESSIONS.session, credentials)
    messages = sms_rows(SESSIONS.session, workflow)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.executemany("INSERT OR IGNORE INTO account_sms VALUES (?,?,?)",
                       ((key, *value) for key, value in messages.items()))


def run_sync(folder, credentials):
    sessions = []
    claim = None
    try:
        claim = (store.DATA / "sms-sync.lock").open("a")
        fcntl.flock(claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
        workflows = workflow_inventory(folder)
        with store.connection() as db:
            ensure_schema(db)
        with LOCK:
            STATE["total"] = len(workflows)
        with ThreadPoolExecutor(max_workers=6) as workers:
            pending = [workers.submit(sync_workflow, workflow, credentials, sessions) for workflow in workflows]
            for future in as_completed(pending):
                error = future.exception()
                with LOCK:
                    STATE["done"] += 1
                    if error:
                        STATE["errors"] += 1
                        STATE["last_error"] = str(error) if isinstance(error, calling.CallingError) else "No se pudo importar un flujo de SMS."
        with store.connection() as db:
            count = db.execute("SELECT COUNT(*) FROM account_sms").fetchone()[0]
        with LOCK:
            STATE.update(status="partial" if STATE["errors"] else "done", messages=count)
            finished = json.dumps(STATE)
        with store.connection() as db:
            db.execute("INSERT OR REPLACE INTO settings (key,value) VALUES ('sms_sync_result',?)", (finished,))
    except BlockingIOError:
        with LOCK:
            STATE.update(status="partial", last_error="Ya hay una sincronización de SMS en curso en otro proceso.")
    except Exception:
        logger.exception("No se pudo completar la sincronización de SMS.")
        with LOCK:
            STATE.update(status="error", last_error="No se pudo sincronizar la carpeta de SMS.")
    finally:
        for session in sessions:
            session.close()
        if claim is not None:
            claim.close()


@router.get("/sync")
def status():
    with LOCK:
        current = dict(STATE)
    if current["status"] != "idle":
        return current
    with store.connection() as db:
        saved = db.execute("SELECT value FROM settings WHERE key='sms_sync_result'").fetchone()
    return json.loads(saved["value"]) if saved else current


@router.post("/sync", status_code=202)
def start_sync(request: Request):
    origin = request.headers.get("origin")
    if origin not in (None, "http://127.0.0.1:8765", "http://localhost:8765"):
        raise HTTPException(403, "La sincronización se inicia desde el dashboard local.")
    credentials = store.load_private(calling.CREDENTIALS_FILE)
    if not credentials:
        raise HTTPException(422, "Configura las credenciales de AiRudder.")
    folder = next((row["desktop_path"] for row in store.settings()["drive_folders"]
                   if row["folder_id"] == SMS_FOLDER), "")
    if not folder or not Path(folder).is_dir():
        raise HTTPException(422, "Guarda la ruta de la carpeta SMS de Drive en Centro de conexiones.")
    with LOCK:
        if STATE["status"] != "running":
            STATE.clear()
            STATE.update(status="running", total=0, done=0, errors=0, messages=0)
            Thread(target=run_sync, args=(Path(folder), credentials), daemon=True).start()
        return dict(STATE)


def called_cohort(db, snapshot, start, end):
    key = snapshot, start, end, store.dashboard_revision(db, ("calling", "drive", "manual", "inbox"))
    with LOCK:
        if key in COHORTS:
            return COHORTS[key]
    accounts = defaultdict(set)
    for row in db.execute("""SELECT json_extract(payload,'$.account_id') AS account,
                                    json_extract(payload,'$.dpd') AS bucket
        FROM records WHERE kind='assignments' AND source='drive' AND json_extract(payload,'$.cut')=?""", (snapshot,)):
        if row["account"] and row["bucket"]:
            accounts[account_key(row["account"])].add(row["bucket"])
    eligible = {key: next(iter(buckets)) for key, buckets in accounts.items() if len(buckets) == 1}
    worked = db.execute("""SELECT DISTINCT json_extract(payload,'$.account_id') AS account
        FROM records INDEXED BY records_source_date
        WHERE source IN ('calling','drive','manual','inbox') AND kind='calls'
          AND json_extract(payload,'$.date') BETWEEN ? AND ?
          AND json_extract(payload,'$.account_id') IN (SELECT value FROM json_each(?))""",
                        (start, end, json.dumps([value for account in eligible for value in (account, account + ".0")])))
    called = {account_key(row["account"]): eligible[account_key(row["account"])] for row in worked}
    with LOCK:
        if len(COHORTS) >= 12:
            COHORTS.pop(next(iter(COHORTS)))
        COHORTS[key] = called, eligible
    return called, eligible


@router.get("/intensity")
def intensity(cut: str, start: Optional[date] = None, end: Optional[date] = None, dpd: Optional[str] = None,
              report: str = ""):
    snapshot = REPORT_CUTS.get(cut) if report == "Openbank_Report (13).xlsx" else None
    if not snapshot:
        return {"groups": {}}
    cutoff = date.fromisoformat(snapshot[:10]) - timedelta(days=1)
    end_day = min(end, cutoff) if end else cutoff
    # The historical report publishes November activity. Earlier cuts use their own snapshot month.
    start_day = start or (date(2026, 11, 6) if end_day >= date(2026, 11, 6) else end_day.replace(day=1))
    if start_day > end_day:
        return {"groups": {}}
    with store.connection() as db:
        has_sms = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_sms'").fetchone()
        rows = db.execute("SELECT account_id, COUNT(*) AS messages FROM account_sms WHERE day BETWEEN ? AND ? GROUP BY account_id",
                          (start_day.isoformat(), end_day.isoformat())).fetchall() if has_sms else []
        blaster_rows = blaster.grouped_attempts(db, start_day.isoformat(), end_day.isoformat())
        if not rows and not blaster_rows:
            return {"groups": {}, "sync": status()["status"]}
        cohort, eligible = called_cohort(db, snapshot, start_day.isoformat(), end_day.isoformat())
        published = store.get_snapshot(db)
        expected = (published.get("totals", {}).get(cut, {}).get("assigned")
                    if published and published["filename"] == report else None)
    bucket_filter = dpd.replace(" ", "") if dpd else None
    clients = Counter(bucket for bucket in cohort.values() if not bucket_filter or bucket_filter == bucket)
    messages = Counter()
    for row in rows:
        bucket = cohort.get(row["account_id"])
        if bucket in clients:
            messages[bucket] += row["messages"]
    def result(count, total):
        return {"clients": count, "messages": total, "per_client": total / count if count else None}
    groups = {key: result(count, messages[key]) for key, count in clients.items()} if rows else {}
    advanced = [key for key in clients if key in ("2PV", "3PV", "WO")]
    if rows and advanced:
        groups["Bucket 2 o más"] = result(sum(clients[key] for key in advanced), sum(messages[key] for key in advanced))
    blaster_groups = {}
    if blaster_rows:
        attempts_by_account, first_day, last_day = blaster_rows
        blaster_cohort = {**cohort, **{account: eligible[account] for account in attempts_by_account if account in eligible}}
        counts = Counter(bucket for bucket in blaster_cohort.values() if not bucket_filter or bucket_filter == bucket)
        totals = Counter()
        for account, attempts in attempts_by_account.items():
            bucket = blaster_cohort.get(account)
            if bucket in counts:
                totals[bucket] += attempts
        selected = [key for key in counts if key in ("2PV", "3PV", "WO")]
        if selected:
            counts["Bucket 2 o más"] = sum(counts[key] for key in selected)
            totals["Bucket 2 o más"] = sum(totals[key] for key in selected)
        blaster_groups = {key: {"clients": count, "attempts": totals[key], "per_client": totals[key] / count}
                          for key, count in counts.items()}
    return {"groups": groups, "blaster_groups": blaster_groups,
            "blaster_start": first_day if blaster_rows else None, "blaster_end": last_day if blaster_rows else None,
            "start": start_day.isoformat(), "end": end_day.isoformat(),
            "base_accounts": len(eligible), "expected_accounts": expected, "sync": status()["status"]}



# Use the same routes on a loopback-only listener during an ongoing Calling sync.
local_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
local_app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
local_app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:8765", "http://localhost:8765"],
                         allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
local_app.include_router(router)
local_app.include_router(payment_observations.router)
