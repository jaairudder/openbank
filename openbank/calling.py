"""Read calling task results from the documented AiRudder Collection APIs."""
import json
import fcntl
import logging
from datetime import datetime, timezone
from itertools import count
from threading import Event, Thread
from zoneinfo import ZoneInfo

import requests

from .contact import connection_result, intention_code
from .imports import ImportError, MAX_ROWS
from .store import DATA, connection, load_private, log, save_records

API = "https://api.airudder.com/service/cloud"
CREDENTIALS_FILE = DATA / "calling-credentials.json"
TIMEZONE = ZoneInfo("America/Mexico_City")
logger = logging.getLogger(__name__)


class CallingError(ValueError):
    pass


class StopRequested(Exception):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def call_api(session, method, path, result_type=dict, **parameters):
    try:
        with session.request(method, API + path, timeout=(10, 60), stream=True,
                             allow_redirects=False, **parameters) as response:
            if response.status_code in (401, 403):
                raise CallingError("AiRudder rechazó el acceso. Revisa las credenciales y el permiso de la tarea.")
            if response.status_code == 429:
                raise CallingError("AiRudder limitó las consultas. Intenta sincronizar en unos minutos.")
            if response.status_code != 200:
                raise CallingError(f"AiRudder devolvió un estado HTTP {response.status_code}.")
            content = bytearray()
            for chunk in response.iter_content(chunk_size=128 * 1024):
                content.extend(chunk)
                if len(content) > 25 * 1024 * 1024:
                    raise CallingError("La respuesta de AiRudder supera 25 MiB.")
        body = json.loads(content)
    except (ValueError, requests.RequestException) as exc:
        if isinstance(exc, CallingError):
            raise
        raise CallingError("No se pudo leer la respuesta de AiRudder.") from exc
    if not isinstance(body, dict) or str(body.get("code")) != "200" or not isinstance(body.get("data"), result_type):
        raise CallingError("AiRudder no devolvió un resultado válido. Revisa la tarea y sus permisos.")
    return body["data"]


def value_id(value):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        value = str(value).strip()
        if value and len(value) <= 300:
            return value
    return None


def call_datetime(value):
    if not isinstance(value, str) or "T" not in value and " " not in value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.year < 2000:
            return None
        return moment
    except ValueError:
        return None


def normalized_calls(data, identity_field, campaign, task=None, task_name=None):
    details = data.get("detail")
    if not isinstance(details, list) or len(details) > MAX_ROWS:
        raise CallingError("La respuesta no contiene una lista válida de llamadas.")
    records = []
    missing_account = missing_call = incomplete_attempts = 0
    for detail in details:
        if not isinstance(detail, dict):
            raise CallingError("El formato del detalle de llamadas no es válido.")
        account = value_id(detail.get("case_id")) or (value_id(detail.get(identity_field)) if identity_field else None)
        attempts = {}
        redials = detail.get("RedailCall", [])
        if not isinstance(redials, list):
            redials = []
        for call in [*redials, detail]:
            if not isinstance(call, dict):
                continue
            identity = value_id(call.get("CallID"))
            moment = call_datetime(call.get("CallDialTime")) or call_datetime(call.get("CallStartTime"))
            if not identity or not moment:
                missing_call += 1
                continue
            previous = attempts.get(identity, {})
            record = {"call_id": identity, "account_id": account, "channel": "LLAMADA"}
            if task:
                record.update(task=task, task_name=task_name or task)
            if campaign:
                record["campaign"] = campaign
            if moment.tzinfo is not None:
                local = moment.astimezone(TIMEZONE)
                record.update(date=local.date().isoformat(), call_hour=local.hour)
            contacted = connection_result(call.get("Result", call.get("result")))
            if contacted is not None:
                record["contacted"] = contacted
            intention = intention_code(call.get("Intention")) or intention_code(call.get("intention"))
            if intention:
                record["intention"] = intention
            attempts[identity] = {**previous, **record}
        count = detail.get("CallTimes")
        if type(count) is int and count > len(attempts):
            incomplete_attempts += count - len(attempts)
        if not account:
            missing_account += len(attempts)
        for identity, record in attempts.items():
            records.append(("calls", identity, record))
            if len(records) > MAX_ROWS:
                raise CallingError("La tarea supera el máximo local de 150,000 intentos.")
    return records, missing_account, missing_call, incomplete_attempts


def task_rows(payload, key):
    rows = payload.get(key) if key else payload
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CallingError("AiRudder devolvió un listado de tareas con formato inesperado.")
    return rows


def list_pages(fetch, rows_key, id_key):
    seen = set()
    for page in count(1):
        payload = fetch(page)
        rows = task_rows(payload, rows_key)
        if not rows:
            if rows_key and type(payload.get("count")) is int and len(seen) < payload["count"]:
                raise CallingError("AiRudder terminó la paginación antes de devolver todas las tareas.")
            return
        previous_size = len(seen)
        for row in rows:
            identity = value_id(row.get(id_key))
            if not identity:
                raise CallingError("AiRudder listó una tarea sin identificador.")
            if identity not in seen:
                seen.add(identity)
                yield row, identity
        if len(seen) == previous_size:
            raise CallingError("AiRudder repitió una página. El listado puede estar incompleto.")
        if rows_key and type(payload.get("count")) is int and len(seen) >= payload["count"]:
            return


def sync_task(session, task, kind, identity_field, campaign, listed_name):
    label = listed_name or ("Workflow " if kind == "workflow" else "Tarea ") + task
    try:
        if kind == "workflow":
            data = call_api(session, "POST", "/workflow/taskdetail", json={"task_id": task})
        else:
            data = call_api(session, "GET", "/detail", params={"TaskID": task})
        task_name = listed_name or value_id(data.get("TaskName")) or task
        group = campaign or value_id(data.get("workflow_name")) or task_name
        records, missing_account, missing_call, incomplete = normalized_calls(data, identity_field, group, task, task_name)
        notes = []
        if missing_account:
            notes.append(f"{missing_account} intentos sin identificador de cuenta.")
        if missing_call:
            notes.append(f"{missing_call} entradas sin ID o fecha de llamada válida.")
        if incomplete:
            notes.append(f"La API informa {incomplete} intentos adicionales sin detalle verificable.")
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not records:
                log(db, "calling", label, "empty", " ".join(["La tarea no devolvió intentos con ID y fecha.", *notes]), 0)
                remember_step(db, "task:" + task, tasks=1)
                return
            saved = save_records(db, "calling", records)
            detail = "Se guardaron intentos de llamada." if saved else "Los intentos ya estaban guardados."
            log(db, "calling", label, "ok" if saved else "duplicate", " ".join([detail, *notes]), saved)
            remember_step(db, "task:" + task, tasks=1, saved=saved)
    except (CallingError, ImportError) as exc:
        with connection() as db:
            if remember_step(db, "task:" + task, tasks=1, errors=1):
                log(db, "calling", label, "error", str(exc))


def job_status():
    with connection() as db:
        row = db.execute("""SELECT status,tasks,saved,errors,started_at,finished_at,total_tasks,detected_tasks,
                            current_task,current_campaign,failed_tasks,inventory_partial
                            FROM calling_sync WHERE id=1""").fetchone()
    return dict(row) if row else {"status": "idle"}


def queue_job(account_field):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM calling_sync WHERE id=1 AND status='running'").fetchone():
            db.execute("DELETE FROM calling_sync_steps")
            db.execute("DELETE FROM calling_sync_plan")
            db.execute("""INSERT OR REPLACE INTO calling_sync (id,status,account_field,started_at)
                          VALUES (1,'running',?,?)""", (account_field, utc_now()))


def remember_step(db, key, tasks=0, saved=0, errors=0):
    added = db.execute("INSERT OR IGNORE INTO calling_sync_steps VALUES (?)", (key,)).rowcount
    if added:
        db.execute("""UPDATE calling_sync SET tasks=tasks+?, saved=saved+?, errors=errors+?,
                      failed_tasks=failed_tasks+? WHERE id=1""", (tasks, saved, errors, errors if tasks else 0))
    return bool(added)


def finish_job():
    with connection() as db:
        db.execute("""UPDATE calling_sync SET finished_at=?,current_task=NULL,current_campaign=NULL,
                      status=CASE WHEN errors=0 THEN 'done' WHEN errors<tasks OR saved>0 THEN 'partial'
                      ELSE 'error' END WHERE id=1""", (utc_now(),))


class SyncWorker:
    def __init__(self):
        self.wake = Event()
        self.stop = Event()
        self.thread = Thread(target=self.work, name="calling-sync", daemon=True)
        self.thread.start()

    def work(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.run_pending()
            except Exception:
                logger.exception("No se pudo actualizar la sincronización de Calling")
            self.wake.wait(3)

    def run_pending(self):
        if job_status()["status"] != "running":
            return
        with (DATA / "calling-sync.lock").open("a") as claim:
            try:
                fcntl.flock(claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            with connection() as db:
                job = db.execute("SELECT account_field FROM calling_sync WHERE id=1 AND status='running'").fetchone()
                if not job:
                    return
                steps = {row["key"] for row in db.execute("SELECT key FROM calling_sync_steps")}
            credentials = load_private(CREDENTIALS_FILE)
            if not credentials:
                with connection() as db:
                    if remember_step(db, "error:credentials", errors=1):
                        log(db, "calling", "Autenticación de Calling", "error", "Guarda primero APPKey y APPSecret.")
                finish_job()
                return
            run_all(credentials, job["account_field"], self.stop, steps)

    def close(self):
        self.stop.set()
        self.wake.set()


def authorized_session(session, credentials):
    session.headers.update({"User-Agent": "AIRUDDER", "Accept": "application/json"})
    auth = call_api(session, "POST", "/auth", json=credentials)
    token = auth.get("token")
    if not isinstance(token, str) or not token:
        raise CallingError("AiRudder no devolvió un token de acceso.")
    session.headers["Authorization"] = "Token " + token


def discover_tasks(session, stop, record_error, on_found=None):
    found = {}

    def request(method, path, *args, **kwargs):
        if stop.is_set():
            raise StopRequested
        return call_api(session, method, path, *args, **kwargs)

    def add(identity, kind, campaign=None, name=None):
        if identity not in found:
            found[identity] = (identity, kind, campaign, name)
            if on_found:
                on_found(len(found))

    try:
        workflows = list_pages(lambda page: request("GET", "/workflow/instancelist",
                               params={"page": page, "size": 10}), "lists", "workflow_id")
        for workflow, workflow_id in workflows:
            try:
                nodes = request("GET", "/workflow/nodetasklist", params={"workflow_id": workflow_id})
                for node in task_rows(nodes, "lists"):
                    if node.get("type") != "call":
                        continue
                    node_id = value_id(node.get("nodetask_id"))
                    if not node_id:
                        raise CallingError("AiRudder devolvió un nodo de llamadas sin identificador.")
                    try:
                        listing = request("POST", "/workflow/tasklist",
                                          json={"workflow_id": workflow_id, "nodetask_id": node_id})
                        for task in task_rows(listing, "rows"):
                            identity = value_id(task.get("task_id"))
                            if not identity:
                                raise CallingError("AiRudder devolvió una tarea saliente sin identificador.")
                            add(identity, "workflow", value_id(workflow.get("name")), value_id(task.get("task_name")))
                    except CallingError as exc:
                        record_error("Nodo de Workflow " + node_id, exc)
            except CallingError as exc:
                record_error("Workflow " + workflow_id, exc)
    except CallingError as exc:
        record_error("Listado de Workflow", exc)
    try:
        standard = list_pages(lambda page: request("GET", "/list", list,
                              params={"Page": page, "Number": 10}), None, "TaskID")
        for task, identity in standard:
            add(identity, "standard", name=value_id(task.get("TaskName")))
    except CallingError as exc:
        record_error("Listado de Calling estándar", exc)
    return list(found.values())


def run_all(credentials, identity_field, stop, steps):
    def check_stop():
        if stop.is_set():
            raise StopRequested

    def record_error(label, exc):
        with connection() as db:
            if remember_step(db, "error:" + label, errors=1):
                log(db, "calling", label, "error", str(exc))

    def inventory_error(label, exc):
        record_error(label, exc)
        with connection() as db:
            db.execute("UPDATE calling_sync SET inventory_partial=1 WHERE id=1")

    def update_detected(detected):
        if detected == 1 or detected % 25 == 0:
            with connection() as db:
                db.execute("UPDATE calling_sync SET detected_tasks=? WHERE id=1", (detected,))

    try:
        with requests.Session() as session:
            check_stop()
            authorized_session(session, credentials)
            with connection() as db:
                state = db.execute("SELECT total_tasks,tasks FROM calling_sync WHERE id=1").fetchone()
                plan = [tuple(row) for row in db.execute(
                    "SELECT task_id,kind,campaign,task_name FROM calling_sync_plan ORDER BY rowid")]
            if state["total_tasks"] is None:
                plan = discover_tasks(session, stop, inventory_error, update_detected)
                check_stop()
                total = state["tasks"] + sum("task:" + task[0] not in steps for task in plan)
                with connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.executemany("INSERT INTO calling_sync_plan VALUES (?,?,?,?)", plan)
                    db.execute("UPDATE calling_sync SET total_tasks=?,detected_tasks=? WHERE id=1", (total, len(plan)))
            for identity, kind, campaign, name in plan:
                check_stop()
                if "task:" + identity in steps:
                    continue
                with connection() as db:
                    db.execute("UPDATE calling_sync SET current_task=?,current_campaign=? WHERE id=1",
                               (name or identity, campaign))
                sync_task(session, identity, kind, identity_field, campaign, name)
    except StopRequested:
        return
    except CallingError as exc:
        record_error("Autenticación de Calling", exc)
    except Exception:
        logger.exception("No se pudo completar la sincronización de Calling")
        record_error("Sincronización de Calling", "La sincronización se interrumpió. Consulta el historial y vuelve a intentarlo.")
    finish_job()
