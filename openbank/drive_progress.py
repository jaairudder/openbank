"""Background execution and browser-independent status for folder imports."""
import logging
from threading import Lock, Thread

from .sources import sync_drive, sync_drive_desktop, sync_inbox
from .store import failure

logger = logging.getLogger(__name__)


class DriveProgress:
    def __init__(self):
        self.lock = Lock()
        self.job = {"status": "idle"}
        self.folders = {}

    def status(self):
        with self.lock:
            return self.snapshot()

    def snapshot(self):
        return dict(self.job, folders={key: dict(progress) for key, progress in self.folders.items()})

    def start(self, source, folders):
        with self.lock:
            if self.job["status"] != "running":
                self.job = {"status": "running", "folders_total": len(folders), "folders_done": 0,
                            "folder": None, "files_total": None, "files_done": 0,
                            "imported": 0, "duplicates": 0, "errors": 0}
                for folder in folders:
                    if "folder_id" in folder:
                        self.folders[folder["folder_id"]] = {
                            "status": "queued", "files_total": None, "files_done": 0,
                            "imported": 0, "duplicates": 0, "errors": 0,
                        }
                Thread(target=self.run, args=(source, folders), name=f"{source}-import", daemon=True).start()
            return self.snapshot()

    def run(self, source, folders):
        sync = {"drive": sync_drive, "drive-desktop": sync_drive_desktop, "inbox": sync_inbox}[source]
        log_source = "inbox" if source == "inbox" else "drive"
        key = "folder_id" if source == "drive" else "desktop_path"

        try:
            for folder in folders:
                def mark(total, result=None):
                    with self.lock:
                        for state in (self.job, progress):
                            if state is not None:
                                state["files_total"] = total
                                if result:
                                    state["files_done"] += 1
                                    self.count(state, result)

                with self.lock:
                    progress = self.folders.get(folder.get("folder_id"))
                    self.job.update(folder=folder["name"], files_total=None, files_done=0)
                    if progress is not None:
                        progress["status"] = "running"
                try:
                    results = sync(folder[key], progress=mark)
                except Exception:
                    logger.exception("No se pudo sincronizar una carpeta")
                    result = failure(log_source, folder["name"], "Ocurrió un error al leer la carpeta.")
                    results = [result]
                    reported = 0
                else:
                    reported = self.job["files_done"]
                with self.lock:
                    for result in results[reported:]:
                        self.count(self.job, result)
                        if progress is not None:
                            self.count(progress, result)
                    if progress is not None:
                        progress["status"] = "partial" if progress["errors"] else "done"
                    self.job["folders_done"] += 1
                    self.job["folder"] = None
        finally:
            with self.lock:
                self.job["status"] = "partial" if self.job["errors"] else "done"

    @staticmethod
    def count(state, result):
        counter = {"ok": "imported", "duplicate": "duplicates", "error": "errors"}.get(result["status"])
        if counter:
            state[counter] += 1
            if counter == "errors":
                state["last_error"] = result["detail"]
