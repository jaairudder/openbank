"""Local persistence and source audit."""
import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from .auxiliary import parse_auxiliary
from .communication import merge_event
from .imports import DIMENSIONS, ImportError, parse_file
from .portfolio import parse_portfolio
from .report import parse_report

DATA = Path(os.environ.get("OPENBANK_DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
DB = DATA / "openbank.sqlite3"


def write_private(target, values):
    with NamedTemporaryFile("w", dir=target.parent, encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(values, stream)
            stream.flush()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def load_private(path):
    try:
        with path.open(encoding="utf-8") as stream:
            values = json.load(stream)
            return values if isinstance(values, dict) else None
    except (OSError, ValueError):
        return None


@contextmanager
def connection():
    db = sqlite3.connect(DB, timeout=20)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def ensure_observed_payments(db):
    db.execute("""CREATE TABLE IF NOT EXISTS observed_payments (
        payment_date TEXT NOT NULL, account_id TEXT NOT NULL, amount TEXT NOT NULL,
        PRIMARY KEY (payment_date, account_id, amount)
    ) WITHOUT ROWID""")


def save_observed_payments(db, observations):
    changes = db.total_changes
    db.executemany("INSERT OR IGNORE INTO observed_payments VALUES (?,?,?)",
                   ((day, account, amount) for account, day, amount in observations))
    if db.total_changes > changes:
        touch_dashboard(db, "drive")


def observed_payments_summary(db, start, end, include_daily=False, accounts=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observed_payments'").fetchone():
        return {"amount": None, "count": 0, "ambiguous": 0, **({"daily": []} if include_daily else {})}
    days = (start or "0001-01-01", end or "9999-12-31")
    membership = "" if accounts is None else "AND account_id IN (SELECT value FROM json_each(?))"
    arguments = days if accounts is None else (*days, json.dumps(sorted(accounts)))
    rows = db.execute(f"""SELECT payment_date, MIN(amount) AS amount, COUNT(*) AS variants
        FROM observed_payments WHERE payment_date BETWEEN ? AND ? {membership}
        GROUP BY payment_date, account_id""", arguments)
    eligible = defaultdict(list)
    ambiguous = 0
    for row in rows:
        if row["variants"] == 1:
            eligible[row["payment_date"]].append(Decimal(row["amount"]))
        else:
            ambiguous += 1
    count = sum(map(len, eligible.values()))
    result = {"amount": float(sum(sum(values) for values in eligible.values())) if count else None,
              "count": count, "ambiguous": ambiguous}
    if include_daily:
        result["daily"] = [{"label": day, "observed_payments": float(sum(values)), "count": len(values)}
                           for day, values in sorted(eligible.items())]
    return result


def init():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    (DATA / "inbox").mkdir(mode=0o700, exist_ok=True)
    with connection() as db:
        db.execute("PRAGMA journal_mode=WAL")
        ensure_observed_payments(db)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS records (
                kind TEXT, identity TEXT, payload TEXT NOT NULL, source TEXT NOT NULL,
                PRIMARY KEY (kind, identity)
            );
            CREATE TABLE IF NOT EXISTS record_sources (
                kind TEXT NOT NULL, identity TEXT NOT NULL, source TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (kind, identity, source)
            );
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY, filename TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS imports (
                id INTEGER PRIMARY KEY, occurred TEXT NOT NULL, source TEXT NOT NULL,
                filename TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL,
                rows INTEGER, sheets TEXT, digest TEXT
            );
            CREATE INDEX IF NOT EXISTS import_digest ON imports (digest, status);
            CREATE TABLE IF NOT EXISTS dashboard_revisions (source TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS drive_folders (
                folder_id TEXT PRIMARY KEY, name TEXT NOT NULL, desktop_path TEXT NOT NULL DEFAULT '',
                web_url TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS calling_sync (
                id INTEGER PRIMARY KEY CHECK (id = 1), status TEXT NOT NULL, account_field TEXT NOT NULL,
                tasks INTEGER NOT NULL DEFAULT 0, saved INTEGER NOT NULL DEFAULT 0,
                errors INTEGER NOT NULL DEFAULT 0, started_at TEXT NOT NULL, finished_at TEXT
            );
            CREATE TABLE IF NOT EXISTS calling_sync_steps (key TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS calling_sync_plan (
                task_id TEXT PRIMARY KEY, kind TEXT NOT NULL, campaign TEXT, task_name TEXT
            );
        """)
        for table in ("records", "record_sources"):
            db.execute(f"CREATE INDEX IF NOT EXISTS {table}_source_date ON {table}(source, json_extract(payload,'$.date'))")
            db.execute(f"""CREATE INDEX IF NOT EXISTS {table}_source_channel_date
                        ON {table}(source, json_extract(payload,'$.channel'), json_extract(payload,'$.date'))""")
            db.execute(f"""CREATE INDEX IF NOT EXISTS {table}_source_task
                        ON {table}(source, json_extract(payload,'$.task')) WHERE json_extract(payload,'$.task') IS NOT NULL""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(drive_folders)")}
        if "web_url" not in columns:
            db.execute("ALTER TABLE drive_folders ADD COLUMN web_url TEXT NOT NULL DEFAULT ''")
        job_columns = {row["name"] for row in db.execute("PRAGMA table_info(calling_sync)")}
        for name, definition in (
            ("total_tasks", "INTEGER"), ("detected_tasks", "INTEGER NOT NULL DEFAULT 0"),
            ("current_task", "TEXT"), ("current_campaign", "TEXT"),
            ("failed_tasks", "INTEGER NOT NULL DEFAULT 0"),
            ("inventory_partial", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in job_columns:
                db.execute(f"ALTER TABLE calling_sync ADD COLUMN {name} {definition}")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(reports)")}
        if "source" not in columns:
            db.execute("ALTER TABLE reports ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        db.execute("""UPDATE reports SET source=COALESCE((
                        SELECT imports.source FROM imports WHERE imports.filename=reports.filename
                          AND imports.status='ok' AND imports.detail='Reporte histórico cargado.'
                        ORDER BY imports.id DESC LIMIT 1
                     ), 'manual') WHERE source=''""")
        db.execute("""INSERT OR IGNORE INTO drive_folders (folder_id, name, desktop_path)
                      SELECT value, 'Google Drive', COALESCE(
                          (SELECT value FROM settings WHERE key='drive_desktop_folder'), '')
                      FROM settings WHERE key='drive_folder' AND value != ''""")


def log(db, source, filename, status, detail, count=None, sheets=None, digest=None):
    db.execute("""INSERT INTO imports (occurred,source,filename,status,detail,rows,sheets,digest)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (datetime.now(timezone.utc).isoformat(timespec="seconds"), source, filename, status, detail,
                count, json.dumps(sheets, ensure_ascii=False) if sheets else None, digest))
    return {"filename": filename, "source": source, "status": status, "detail": detail, "rows": count, "sheets": sheets}


def failure(source, filename, detail):
    with connection() as db:
        return log(db, source, filename, "error", detail)

def touch_dashboard(db, source):
    db.execute("""INSERT INTO dashboard_revisions VALUES (?,1)
                 ON CONFLICT(source) DO UPDATE SET revision=revision+1""", (source,))


def dashboard_revision(db, sources):
    versions = {row["source"]: row["revision"] for row in db.execute("SELECT source,revision FROM dashboard_revisions")}
    return tuple((source, versions.get(source, 0)) for source in sources) if sources else tuple(sorted(versions.items()))


def save_records(db, source, records):
    prepared = {}
    for kind, identity, record in records:
        key = (kind, identity)
        value = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if key in prepared and prepared[key] != value:
            raise ImportError(f"El origen tiene versiones distintas del mismo registro en {kind}.")
        prepared[key] = value
    count = 0
    source_changes = 0
    for (kind, identity), value in prepared.items():
        incoming_value = value
        existing = db.execute("SELECT payload,source FROM records WHERE kind=? AND identity=?", (kind, identity)).fetchone()
        if existing and existing["source"] != source:
            db.execute("INSERT OR IGNORE INTO record_sources VALUES (?,?,?,?)",
                       (kind, identity, existing["source"], existing["payload"]))
        if existing and source == "calling":
            previous = db.execute("SELECT payload FROM record_sources WHERE kind=? AND identity=? AND source=?",
                                  (kind, identity, source)).fetchone()
            if previous or existing["source"] == source:
                previous_payload = json.loads((previous or existing)["payload"])
                fields = {key: item for key, item in json.loads(value).items() if item is not None}
                incoming_value = json.dumps({**previous_payload, **fields}, ensure_ascii=False, sort_keys=True)
        if existing and kind == "channel_events":
            stored = db.execute("SELECT payload FROM record_sources WHERE kind=? AND identity=? AND source=?",
                                (kind, identity, source)).fetchone()
            old = json.loads(existing["payload"])
            previous = json.loads(stored["payload"]) if stored else old if existing["source"] == source else None
            try:
                incoming_value = json.dumps(merge_event(previous, json.loads(value)), sort_keys=True)
                value = json.dumps(merge_event(old, json.loads(incoming_value)), sort_keys=True)
            except ValueError as exc:
                raise ImportError(str(exc)) from exc
        source_changes += db.execute("""INSERT INTO record_sources VALUES (?,?,?,?) ON CONFLICT(kind,identity,source)
                      DO UPDATE SET payload=excluded.payload WHERE record_sources.payload<>excluded.payload""",
                                     (kind, identity, source, incoming_value)).rowcount
        if existing and kind == "calls" and (source == "calling" or existing["source"] == "calling"):
            old, incoming = json.loads(existing["payload"]), json.loads(value)
            if old.get("account_id") and incoming.get("account_id") and old["account_id"] != incoming["account_id"]:
                raise ImportError("Un intento de Calling ya está asociado a otra cuenta.")
            merged = {**old, **{key: item for key, item in incoming.items() if item is not None}}
            if source == "calling" and existing["source"] != source:
                merged.update({key: item for key, item in old.items() if item is not None})
            value = json.dumps(merged, ensure_ascii=False, sort_keys=True)
        if existing and existing["payload"] == value:
            continue
        if existing and kind != "channel_events" and "calling" not in (source, existing["source"]) and (existing["source"] != source or json.loads(existing["payload"])["account_id"] != json.loads(value)["account_id"]):
            raise ImportError(f"Hay un identificador de {kind} en conflicto. Verifica su cuenta y fuente de origen.")
        db.execute("""INSERT INTO records VALUES (?,?,?,?) ON CONFLICT(kind, identity)
                      DO UPDATE SET payload=excluded.payload""", (kind, identity, value, source))
        count += 1
    if count or source_changes:
        touch_dashboard(db, source)
    return count


def ingest(source, filename, payload):
    return ingest_stream(source, filename, BytesIO(payload))


def ingest_stream(source, filename, stream):
    filename = Path(filename).name[:300]
    if not stream.seek(0, os.SEEK_END):
        return failure(source, filename, "El archivo está vacío.")
    stream.seek(0)
    hasher = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        hasher.update(chunk)
    digest = hasher.hexdigest()
    stream.seek(0)
    with connection() as db:
        if db.execute("SELECT 1 FROM imports WHERE digest=? AND source=? AND status='ok'", (digest, source)).fetchone():
            return log(db, source, filename, "duplicate", "El contenido ya fue importado.", 0, digest=digest)
    try:
        suffix = Path(filename).suffix.lower()
        excel = suffix == ".xlsx"
        snapshot = parse_report(stream) if excel else None
        stream.seek(0)
        observations = [] if source == "drive" else None
        portfolio = None if snapshot else parse_portfolio(filename, stream, observed=observations)
        stream.seek(0)
        auxiliary = parse_auxiliary(filename, stream) if suffix == ".json" or excel and not snapshot and not portfolio else None
        stream.seek(0)
        if snapshot:
            sheets = snapshot["sheets"]
        elif auxiliary:
            count, sheets, detail = auxiliary
        else:
            records, sheets = portfolio or parse_file(filename, stream)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM imports WHERE digest=? AND source=? AND status='ok'", (digest, source)).fetchone():
                return log(db, source, filename, "duplicate", "El contenido ya fue importado.", 0, digest=digest)
            if snapshot:
                db.execute("INSERT INTO reports (filename,payload,source) VALUES (?,?,?)",
                           (filename, json.dumps(snapshot, ensure_ascii=False), source))
                touch_dashboard(db, source)
                count = len(snapshot["cohorts"])
                detail = "Reporte histórico cargado."
            elif not auxiliary:
                count = save_records(db, source, records)
                if portfolio:
                    if observations:
                        save_observed_payments(db, observations)
                    detail = "Base por fecha y Shot. El estatus PAGADO se registró como regularización."
                elif sheets and sheets[0].get("kind") == "call_export":
                    detail = sheets[0]["note"]
                else:
                    detail = "Registros guardados o actualizados." if count else "Todos los registros ya estaban guardados."
            return log(db, source, filename, "ok", detail, count, sheets, digest)
    except ImportError as exc:
        return failure(source, filename, str(exc))


def get_snapshot(db, sources=()):
    query = "SELECT filename,payload FROM reports"
    if sources:
        choices = ",".join("?" for _ in sources)
        query += f""" WHERE COALESCE(NULLIF(reports.source,''), (
                    SELECT imports.source FROM imports WHERE imports.filename=reports.filename
                      AND imports.status='ok' AND imports.detail='Reporte histórico cargado.'
                    ORDER BY imports.id DESC LIMIT 1
                 ), 'manual') IN ({choices})"""
    row = db.execute(query + " ORDER BY id DESC LIMIT 1", sources).fetchone()
    if row:
        return dict(json.loads(row["payload"]), filename=row["filename"])
    return None


def records_query(sources):
    if not sources:
        payments, arguments = records_query(("drive",))
        return (f"SELECT kind,payload FROM records WHERE kind<>'payments' "
                f"UNION ALL SELECT kind,payload FROM ({payments}) WHERE kind='payments'"), arguments
    choices = ",".join("?" for _ in sources)
    query = f"""SELECT kind,identity,payload,rowid AS ordering FROM record_sources WHERE source IN ({choices})
              AND (kind<>'payments' OR source='drive')
            UNION ALL
            SELECT r.kind,r.identity,r.payload,0 FROM records r WHERE r.source IN ({choices})
              AND (r.kind<>'payments' OR r.source='drive')
              AND NOT EXISTS(SELECT 1 FROM record_sources own WHERE own.kind=r.kind AND own.identity=r.identity AND own.source=r.source)
    """
    if len(sources) == 1:
        return f"SELECT kind,payload FROM ({query})", (*sources, *sources)
    query = f"""SELECT kind,payload FROM (
        SELECT kind,payload, ROW_NUMBER() OVER (PARTITION BY kind,identity ORDER BY ordering DESC) AS priority
        FROM ({query})
    ) WHERE priority=1"""
    return query, (*sources, *sources)


def dashboard_records(db, query, arguments, filters, accounts=None, exact_cut=False, kind=None):
    clauses, values = [], list(arguments)
    if kind is not None:
        clauses.append("kind=?")
        values.append(kind)
    for key in (*DIMENSIONS, "task"):
        if not filters.get(key):
            continue
        if key == "cut" and not exact_cut:
            # The comparison still needs every cut under the other active filters.
            clauses.append("json_extract(payload,'$.cut') <> ''")
        else:
            clauses.append(f"json_extract(payload,'$.{key}')=?")
            values.append(filters[key])
    if accounts is not None:
        clauses.append("json_extract(payload,'$.account_id') IN (SELECT value FROM json_each(?))")
        values.append(json.dumps(list(accounts)))
    for key, operator in (("start", ">="), ("end", "<=")):
        if filters.get(key):
            clauses.append(f"json_extract(payload,'$.date'){operator}?")
            values.append(filters[key])
    if clauses:
        query = f"SELECT kind,payload FROM ({query}) WHERE " + " AND ".join(clauses)
    return [(row["kind"], json.loads(row["payload"])) for row in db.execute(query, values)]


def dashboard_dimension_rows(db, query, arguments):
    keys = (*DIMENSIONS, "task", "task_name", "snapshot")
    fields = ",".join(f"json_extract(payload,'$.{key}') AS {key}" for key in keys)
    grouping = ",".join(keys)
    return db.execute(f"""SELECT {fields}, MIN(json_extract(payload,'$.date')) AS date_min,
                          MAX(json_extract(payload,'$.date')) AS date_max
                          FROM ({query}) GROUP BY {grouping}""", arguments)


def settings():
    with connection() as db:
        values = {row["key"]: row["value"] for row in db.execute("SELECT key,value FROM settings")}
        folders = [dict(row) for row in db.execute("SELECT folder_id, name, desktop_path, web_url FROM drive_folders ORDER BY name COLLATE NOCASE")]
    for folder in folders:
        if not folder["web_url"]:
            folder["web_url"] = "https://drive.google.com/drive/folders/" + folder["folder_id"]
    return {"drive_folder": values.get("drive_folder", ""), "inbox": str(DATA / "inbox"),
            "local_folder": values.get("local_folder", str(DATA / "inbox")),
            "drive_desktop_folder": values.get("drive_desktop_folder", ""),
            "drive_folders": folders,
            "drive_credentials_ready": bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")),
            "timezone": "America/Mexico_City"}


def put_drive_folder(folder_id, name, web_url="", previous_id=None):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if previous_id is not None:
            result = db.execute("""UPDATE drive_folders SET folder_id=?, name=?, web_url=?,
                        desktop_path=CASE WHEN folder_id=? THEN desktop_path ELSE '' END WHERE folder_id=?""",
                                (folder_id, name, web_url, folder_id, previous_id))
            if not result.rowcount:
                raise LookupError("La carpeta ya no está registrada.")
            if previous_id != folder_id:
                db.execute("UPDATE settings SET value=? WHERE key='drive_folder' AND value=?", (folder_id, previous_id))
                if db.execute("SELECT 1 FROM settings WHERE key='drive_folder' AND value=?", (folder_id,)).fetchone():
                    db.execute("UPDATE settings SET value='' WHERE key='drive_desktop_folder'")
        else:
            db.execute("""INSERT INTO drive_folders (folder_id,name,web_url) VALUES (?,?,?)
                          ON CONFLICT(folder_id) DO UPDATE SET name=excluded.name,
                          web_url=COALESCE(NULLIF(excluded.web_url,''),drive_folders.web_url)""",
                       (folder_id, name, web_url))
