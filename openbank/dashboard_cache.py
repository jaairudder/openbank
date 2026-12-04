"""Bounded response and filter caches for the local dashboard."""
from collections import OrderedDict
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

_MODULES = ("app.py", "metrics.py", "store.py", "briefing.py", "report.py", "contact.py", "communication.py",
            "dashboard_cache.py")
_VERSION = sha256(b"".join(Path(__file__).with_name(name).read_bytes() for name in _MODULES)).hexdigest()


class DashboardCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.entries = OrderedDict()
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            if key not in self.entries:
                return None
            self.entries.move_to_end(key)
            return self.entries[key]

    def put(self, key, value):
        with self.lock:
            self.entries[key] = value
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)


responses = DashboardCache(18)
inventories = DashboardCache(8)


def load_drive_summary(directory, revision):
    try:
        with (directory / "drive-dashboard-summary.json").open(encoding="utf-8") as stream:
            entry = json.load(stream)
        if entry["version"] == _VERSION and entry["revision"] == dict(revision):
            return entry["data"], entry["inventory"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def save_drive_summary(directory, revision, data, inventory):
    temporary = None
    try:
        with NamedTemporaryFile("w", dir=directory, encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"version": _VERSION, "revision": dict(revision), "data": data, "inventory": inventory},
                      stream, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(directory / "drive-dashboard-summary.json")
    except OSError:
        pass
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
