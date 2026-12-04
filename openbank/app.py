"""FastAPI entry point for the dashboard and future CRM consumers."""
import json
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import calling, drive_login, payment_observations, sms, store
from .auxiliary import DETAILS as AUXILIARY_DETAILS
from .briefing import historical_briefing, match_snapshot_records, operational_briefing
from .dashboard_cache import inventories, responses
from .drive_progress import DriveProgress
from .metrics import filter_records, record_inventory
from .report import filter_report, ratio
from .sources import sync_drive, sync_drive_desktop, sync_inbox

STATIC = Path(__file__).parent / "static"
CLOUD_PREVIEW = os.getenv("OPENBANK_CLOUD_PREVIEW") == "1"


@asynccontextmanager
async def lifespan(app):
    store.init()
    worker = calling.SyncWorker()
    app.state.calling_worker = worker
    app.state.drive_progress = DriveProgress()
    app.state.local_progress = DriveProgress()
    try:
        yield
    finally:
        worker.close()


app = FastAPI(title="Openbank Collections Dashboard", version="1.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"] + (["*.run.app"] if CLOUD_PREVIEW else []))
app.mount("/assets", StaticFiles(directory=STATIC), name="assets")
app.include_router(sms.router)
app.include_router(payment_observations.router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path == "/api/v1/calling/credentials":
        return JSONResponse({"detail": "Ingresa APPKey y APPSecret válidos."}, status_code=422)
    return await request_validation_exception_handler(request, error)


@app.middleware("http")
async def local_content(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if CLOUD_PREVIEW:
            return JSONResponse({"detail": "Vista previa de solo lectura."}, status_code=403)
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and (urlsplit(origin).netloc != request.url.netloc or urlsplit(origin).scheme != request.url.scheme)
        ):
            return JSONResponse({"detail": "Abre el dashboard desde la dirección local."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", include_in_schema=False)
def home(request: Request):
    if request.url.hostname == "127.0.0.1" and any(key in request.query_params for key in ("state", "code", "error")):
        result = drive_login.finish(request.cookies.get(drive_login.COOKIE), request.query_params.get("state", ""),
                                    request.query_params.get("code"), request.query_params.get("error"))
        response = RedirectResponse("/?google=" + result + "#connections", status_code=303,
                                    headers={"Cache-Control": "no-store"})
        response.delete_cookie(drive_login.COOKIE)
        return response
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/health")
def health():
    with store.connection() as db:
        db.execute("SELECT 1").fetchone()
    return {"status": "ok"}


@app.get("/api/v1/briefing/status", include_in_schema=False)
def briefing_status():
    return {"available": True}


@app.get("/api/v1/dashboard")
def dashboard(mode: Optional[str] = None, start: Optional[date] = None, end: Optional[date] = None,
              cut: Optional[str] = None, dpd: Optional[str] = None, campaign: Optional[str] = None,
              portfolio: Optional[str] = None, channel: Optional[str] = None, task: Optional[str] = None,
              data_source: Literal["all", "calling", "drive", "local"] = "all", briefing: bool = False,
              task_limit: Optional[int] = None):
    if mode not in (None, "report", "records"):
        raise HTTPException(422, "Vista no válida.")
    if start and end and start > end:
        raise HTTPException(422, "La fecha inicial debe ser anterior o igual a la final.")
    if task_limit is not None and not 0 <= task_limit <= 1000:
        raise HTTPException(422, "El límite de tareas debe estar entre 0 y 1000.")
    active_filters = {key: value.isoformat() if isinstance(value, date) else value
                      for key, value in locals().items() if value and key not in ("mode", "data_source", "briefing", "task_limit")}
    sources = {"all": (), "calling": ("calling",), "drive": ("drive",), "local": ("manual", "inbox")}[data_source]
    query, arguments = store.records_query(sources)
    live_cohort = (data_source in ("all", "drive", "calling") and mode != "report"
                   and (data_source == "all" or channel in (None, "LLAMADA")) and not portfolio)
    with store.connection() as db:
        db.execute("BEGIN")
        revision = data_source, store.dashboard_revision(db, ("drive", "calling") if data_source == "calling" and live_cohort else sources)
        key = revision, mode, briefing, task_limit, tuple(sorted(active_filters.items()))
        cached = responses.get(key)
        if cached is not None:
            return cached
        metadata = inventories.get(revision)
        report = store.get_snapshot(db, sources)
        has_records = db.execute(f"SELECT 1 FROM ({query}) LIMIT 1", arguments).fetchone() is not None
        selected_mode = mode or ("records" if has_records or not report else "report")
        records = []
        cohort_scope = None
        if selected_mode == "records" and (has_records or live_cohort):
            if live_cohort:
                base_query, base_args = store.records_query(("drive",))
                base_revision = ("snapshot-cuts", store.dashboard_revision(db, ("drive",)))
                snapshots = inventories.get(base_revision)
                if snapshots is None:
                    snapshots = {row["cut"]: row["day"] for row in db.execute(f"""SELECT DISTINCT
                        json_extract(payload,'$.cut') AS cut, json_extract(payload,'$.date') AS day
                        FROM ({base_query}) WHERE kind='assignments' AND json_extract(payload,'$.snapshot')=1""", base_args)}
                    inventories.put(base_revision, snapshots)
                def cut_order(label):
                    return snapshots[label], int(label.partition("Shot ")[2] or 0)

                latest_cut = max(snapshots, key=cut_order, default=None)
                target = cut or latest_cut
                if target in snapshots:
                    day = snapshots[target]
                    through = min((date.fromisoformat(day) - timedelta(days=1)).isoformat(), active_filters.get("end", day))
                    base_filters = {"cut": target}
                    if dpd:
                        base_filters["dpd"] = dpd
                    records = store.dashboard_records(db, base_query, base_args, base_filters, exact_cut=True)
                    assigned = [row for kind, row in records if kind == "assignments" and row.get("snapshot")]
                    call_filters = {"end": through}
                    if start:
                        call_filters["start"] = start.isoformat()
                    if campaign:
                        call_filters["campaign"] = campaign
                    if task:
                        call_filters["task"] = task
                    accounts = {row["account_id"] for row in assigned}
                    operations = []
                    if channel in (None, "LLAMADA"):
                        operations.extend(store.dashboard_records(db, query, arguments, call_filters,
                                                                  accounts=accounts, kind="calls"))
                    if data_source == "all" and channel is None and not (campaign or task):
                        operations.extend(store.dashboard_records(db, query, arguments, call_filters,
                                                                  accounts=accounts, kind="payments"))
                    linked, cohort_scope = match_snapshot_records(assigned, operations, day, target)
                    cohort_scope.update(through=through, cut=target)
                    if target == latest_cut and not any(kind == "regularizations" for kind, _ in records):
                        prior_cuts = {row["cut"] for row in db.execute(f"""SELECT DISTINCT
                            json_extract(payload,'$.cut') AS cut FROM ({base_query})
                            WHERE kind='regularizations' AND json_extract(payload,'$.snapshot')=1
                            AND json_extract(payload,'$.date')<=?
                            AND (? IS NULL OR json_extract(payload,'$.dpd')=?)""", (*base_args, day, dpd, dpd))
                                      if row["cut"] in snapshots}
                        prior_cut = max((label for label in prior_cuts if cut_order(label) < cut_order(target)),
                                        key=cut_order, default=None)
                        if prior_cut is not None:
                            reference_groups = defaultdict(list)
                            reference_filters = {**base_filters, "cut": prior_cut}
                            for kind, row in store.dashboard_records(db, base_query, base_args, reference_filters, exact_cut=True):
                                if kind in ("assignments", "regularizations") and row.get("snapshot"):
                                    reference_groups[kind].append(row)
                            reference = operational_briefing(reference_groups)

                            def paid_reference(row):
                                return {key: row[key] for key in ("regularized", "regularization_rate",
                                                                  "regularized_balance", "currencies")}

                            cohort_scope["paid_reference"] = {
                                "cut": prior_cut,
                                "summary": paid_reference(reference["summary"]),
                                "groups": {row["label"]: paid_reference(row) for row in reference["groups"]},
                                "advanced": paid_reference(reference["blocks"]["advanced"])
                                if "advanced" in reference["blocks"] else None,
                            }
                    replaced = ("calls", "payments") if data_source == "all" else ("calls",)
                    records = [(kind, row) for kind, row in records if kind not in replaced] + linked
                    if data_source == "all" and channel != "LLAMADA" and not (dpd or campaign or task):
                        event_filters = {"end": through}
                        if start:
                            event_filters["start"] = start.isoformat()
                        if channel:
                            event_filters["channel"] = channel
                        events = store.dashboard_records(db, "SELECT kind,payload FROM records", (), event_filters,
                                                         kind="channel_events")
                        records.extend(events)
                    options, _ = record_inventory(row for _, row in records)
                    options["cut"] = sorted(snapshots)
                    options["date_max"] = day
                    metadata = options, snapshots
                    active_filters = base_filters
                    has_records = bool(records)
            if cohort_scope is None:
                if metadata is None and active_filters:
                    metadata = record_inventory(dict(row) for row in store.dashboard_dimension_rows(db, query, arguments))
                    inventories.put(revision, metadata)
                records = store.dashboard_records(db, query, arguments, active_filters)
    if mode == "report" and not report:
        if CLOUD_PREVIEW:
            return {"has_data": False, "mode": "report", "data_source": data_source, "options": {},
                    "cloud_preview": True}
        raise HTTPException(404, "No hay un reporte histórico cargado.")
    if selected_mode == "report":
        if campaign or portfolio or task:
            raise HTTPException(422, "El reporte histórico no contiene esos filtros.")
        data = filter_report(report, active_filters)
        if not (dpd or channel):
            payment_start, payment_end = active_filters.get("start"), active_filters.get("end")
            if payment_start is None and payment_end is None:
                payment_start, payment_end = data["options"]["date_min"], data["options"]["date_max"]
            with store.connection() as db:
                payments = store.observed_payments_summary(db, payment_start, payment_end)
            data["observed_payments"] = {**payments, "start": payment_start, "end": payment_end}
            data["metrics"]["observed_payments"] = payments["amount"]
        if briefing:
            data["briefing"] = historical_briefing(data)
    else:
        if metadata is None:
            metadata = record_inventory(row for _, row in records)
            inventories.put(revision, metadata)
        data = filter_records(records, active_filters, summarize=operational_briefing if briefing else None,
                              inventory=metadata, task_limit=task_limit)
    data.update(available_modes=(["report"] if report else []) + (["records"] if has_records or not report else []),
                source_file=report["filename"] if data["mode"] == "report" else None,
                data_source=data_source, has_data=bool(report or has_records))
    if cohort_scope is not None:
        def apply_excel_ratios(row):
            row.update(coverage=ratio(row.get("worked"), row.get("assigned")),
                       contact_rate=ratio(row.get("contacted"), row.get("worked")),
                       ptp_rate=ratio(row.get("valid_ptp"), row.get("contacted")),
                       regularization_rate=ratio(row.get("regularized"), row.get("assigned")))
        for row in [data["metrics"], *data["by_cut"], *data["by_dpd"]]:
            apply_excel_ratios(row)
        data["cohort_scope"] = cohort_scope
        if briefing:
            for row in [data["briefing"]["summary"], *data["briefing"]["groups"], *data["briefing"]["blocks"].values()]:
                apply_excel_ratios(row)
            data["briefing"]["cohort_scope"] = cohort_scope
    responses.put(key, data)
    return data


@app.post("/api/v1/imports")
def import_file(file: UploadFile = File(...), source: Literal["manual", "drive"] = Form("manual")):
    filename = Path(file.filename or "archivo").name[:300]
    with open(file.file.fileno(), "rb", closefd=False) as stream:
        return store.ingest_stream(source, filename, stream)


@app.get("/api/v1/history")
def history():
    auxiliary_details = tuple(AUXILIARY_DETAILS.values())
    markers = ",".join("?" for _ in auxiliary_details)
    with store.connection() as db:
        log = [dict(row) for row in db.execute("""SELECT id,occurred,source,filename,status,detail,rows,sheets
                                                  FROM imports ORDER BY id DESC LIMIT 200""")]
        report = store.get_snapshot(db)
        auxiliary = [dict(row) for row in db.execute(f"""SELECT occurred,source,filename,rows,sheets
            FROM imports WHERE status='ok' AND detail IN ({markers}) ORDER BY id DESC LIMIT 100""", auxiliary_details)]
    for row in log:
        row["sheets"] = json.loads(row["sheets"]) if row["sheets"] else []
    for row in auxiliary:
        row["sheets"] = json.loads(row["sheets"])
    return {"imports": log, "auxiliary": auxiliary,
            "report_history": sorted(report["history"], key=lambda row: row["started"], reverse=True) if report else [],
            "report_sheets": report["sheets"] if report else []}


class DriveSettings(BaseModel):
    drive_folder: str


class LocalFolderSettings(BaseModel):
    folder: str = Field(max_length=4096)


class DriveDesktopSettings(LocalFolderSettings):
    folder_id: Optional[str] = None


class DriveFolderSettings(BaseModel):
    drive_folder: str = Field(max_length=500)
    name: str = Field(max_length=100)
    previous_id: Optional[str] = Field(default=None, max_length=200)


def drive_folder_link(folder):
    if re.fullmatch(r"[a-zA-Z0-9_-]{5,200}", folder):
        return folder, ""
    try:
        url = urlsplit(folder)
    except ValueError as exc:
        raise HTTPException(422, "Ingresa el ID o el enlace de una carpeta de Google Drive.") from exc
    match = re.fullmatch(r"/drive/(?:u/[0-9]+/)?folders/([a-zA-Z0-9_-]{5,200})/?", url.path)
    if url.scheme != "https" or url.netloc.lower() != "drive.google.com" or not match:
        raise HTTPException(422, "Ingresa el ID o el enlace de una carpeta de Google Drive.")
    query = urlencode([(key, value) for key, value in parse_qsl(url.query)
                       if key.lower() in ("authuser", "resourcekey")])
    return match.group(1), urlunsplit(("https", "drive.google.com", url.path, query, ""))


@app.get("/api/v1/settings")
def get_settings():
    drive_client, drive_connected = drive_login.status()
    return dict(store.settings(), drive_client_ready=drive_client, drive_user_connected=drive_connected,
                calling_ready=calling.CREDENTIALS_FILE.is_file())


@app.put("/api/v1/settings")
def set_settings(values: DriveSettings):
    folder = values.drive_folder.strip()
    web_url = ""
    if folder:
        folder, web_url = drive_folder_link(folder)
    with store.connection() as db:
        db.execute("INSERT INTO settings VALUES ('drive_folder', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (folder,))
        if folder:
            db.execute("""INSERT INTO drive_folders (folder_id,name,web_url) VALUES (?, 'Google Drive',?)
                         ON CONFLICT(folder_id) DO UPDATE SET web_url=COALESCE(NULLIF(excluded.web_url,''),drive_folders.web_url)""",
                       (folder, web_url))
    return get_settings()


@app.put("/api/v1/drive/folders")
def set_drive_folder(values: DriveFolderSettings):
    name = values.name.strip()
    if not name:
        raise HTTPException(422, "Ingresa un nombre para la carpeta.")
    folder, web_url = drive_folder_link(values.drive_folder.strip())
    try:
        store.put_drive_folder(folder, name, web_url, values.previous_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Ese enlace ya está guardado en otra carpeta.") from exc
    return get_settings()


def finder_path(folder):
    try:
        path = Path(folder.strip()).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(422, "Elige una carpeta disponible en Finder y pega su ruta completa.") from exc
    return str(path)


@app.put("/api/v1/local/settings")
def set_local_folder(values: LocalFolderSettings):
    folder = finder_path(values.folder)
    with store.connection() as db:
        db.execute("""INSERT INTO settings VALUES ('local_folder', ?)
                      ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (folder,))
    return {"local_folder": folder}


@app.get("/api/v1/local/sync")
def local_status(request: Request):
    return dict(request.app.state.local_progress.status(), local_folder=store.settings()["local_folder"])


@app.post("/api/v1/local/sync", status_code=202)
def start_local_job(request: Request):
    folder = store.settings()["local_folder"]
    return request.app.state.local_progress.start("inbox", [{"name": Path(folder).name, "desktop_path": folder}])


@app.put("/api/v1/drive/desktop")
def set_drive_desktop(values: DriveDesktopSettings):
    folder = finder_path(values.folder) if values.folder.strip() else ""
    with store.connection() as db:
        if values.folder_id:
            updated = db.execute("UPDATE drive_folders SET desktop_path=? WHERE folder_id=?", (folder, values.folder_id))
            if not updated.rowcount:
                raise HTTPException(404, "La carpeta de Drive ya no está registrada.")
        else:
            db.execute("""INSERT INTO settings VALUES ('drive_desktop_folder', ?)
                          ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (folder,))
            db.execute("UPDATE drive_folders SET desktop_path=? WHERE folder_id=(SELECT value FROM settings WHERE key='drive_folder')", (folder,))
    return get_settings()


@app.post("/api/v1/drive/client")
async def upload_drive_client(file: UploadFile = File(...)):
    try:
        content = await file.read(32769)
    finally:
        await file.close()
    if len(content) > 32768:
        raise HTTPException(422, "El JSON supera el tamaño permitido.")
    try:
        await run_in_threadpool(drive_login.install_client, content)
    except drive_login.LoginError as exc:
        raise HTTPException(422, str(exc)) from exc
    return get_settings()


@app.post("/api/v1/drive/start")
def start_drive_login(request: Request):
    if request.url.hostname != "127.0.0.1":
        raise HTTPException(422, "Abre el dashboard con la dirección 127.0.0.1 para iniciar sesión con Google.")
    try:
        url, browser_key = drive_login.start(request.url.port or 80)
    except drive_login.LoginError as exc:
        raise HTTPException(422, str(exc)) from exc
    response = JSONResponse({"url": url})
    response.set_cookie(drive_login.COOKIE, browser_key, max_age=drive_login.SESSION_SECONDS,
                        httponly=True, samesite="lax")
    return response


@app.delete("/api/v1/drive/session")
def disconnect_drive():
    drive_login.disconnect()
    return get_settings()


class CallingCredentials(BaseModel):
    app_key: SecretStr = Field(min_length=1, max_length=512)
    app_secret: SecretStr = Field(min_length=1, max_length=512)


@app.put("/api/v1/calling/credentials")
def set_calling_credentials(credentials: CallingCredentials):
    key = credentials.app_key.get_secret_value().strip()
    secret = credentials.app_secret.get_secret_value().strip()
    if not key or not secret:
        raise HTTPException(422, "Ingresa APPKey y APPSecret.")
    store.write_private(calling.CREDENTIALS_FILE, {"APPKey": key, "APPSecret": secret})
    return {"calling_ready": True}


class CallingSyncOptions(BaseModel):
    account_field: Literal["", "Comments", "ExtraA", "ExtraB", "ExtraC"] = ""


@app.get("/api/v1/calling/sync")
def calling_status():
    return calling.job_status()


@app.post("/api/v1/calling/sync", status_code=202)
def sync_calling(options: CallingSyncOptions, request: Request):
    credentials = store.load_private(calling.CREDENTIALS_FILE)
    if not credentials:
        raise HTTPException(422, "Guarda primero APPKey y APPSecret.")
    calling.queue_job(options.account_field)
    request.app.state.calling_worker.wake.set()
    return calling.job_status()


class DriveSyncOptions(BaseModel):
    source: Literal["drive", "drive-desktop"]
    folder_id: Optional[str] = Field(default=None, max_length=200)


@app.get("/api/v1/drive/sync")
def drive_job_status(request: Request):
    return request.app.state.drive_progress.status()


@app.post("/api/v1/drive/sync", status_code=202)
def start_drive_job(values: DriveSyncOptions, request: Request):
    settings = get_settings()
    folders = settings["drive_folders"]
    if values.folder_id:
        folders = [folder for folder in folders if folder["folder_id"] == values.folder_id]
        if not folders:
            raise HTTPException(404, "La carpeta de Drive ya no está registrada.")
    if values.source == "drive-desktop":
        folders = [folder for folder in folders if folder["desktop_path"]]
    elif not (settings["drive_user_connected"] or settings["drive_credentials_ready"]):
        raise HTTPException(422, "Falta autorizar el acceso por API a Google Drive.")
    if not folders:
        raise HTTPException(422, "Configura el acceso o la ruta de Finder de las carpetas que quieres sincronizar.")
    return request.app.state.drive_progress.start(values.source, folders)


@app.post("/api/v1/sync/{source}")
def synchronize(source: str, folder_id: Optional[str] = None):
    if source == "inbox":
        return {"results": sync_inbox()}
    if source in ("drive", "drive-desktop"):
        folders = store.settings()["drive_folders"]
        if folder_id:
            folders = [folder for folder in folders if folder["folder_id"] == folder_id]
            if not folders:
                raise HTTPException(404, "La carpeta de Drive ya no está registrada.")
        results = []
        for folder in folders:
            if source == "drive":
                records = sync_drive(folder["folder_id"])
            elif folder["desktop_path"]:
                records = sync_drive_desktop(folder["desktop_path"])
            else:
                continue
            results.extend(dict(record, folder=folder["name"]) for record in records)
        return {"results": results}
    raise HTTPException(404, "Fuente desconocida.")
