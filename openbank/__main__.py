import argparse
from pathlib import Path

import uvicorn

from .store import ingest_stream, init

parser = argparse.ArgumentParser(description="Openbank Collections Dashboard")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--importar", type=Path)
args = parser.parse_args()
if args.importar:
    init()
    with args.importar.open("rb") as stream:
        result = ingest_stream("manual", args.importar.name, stream)
    print(result["status"], result["detail"])
    if result["status"] == "error":
        raise SystemExit(1)
else:
    uvicorn.run("openbank.app:app", host="127.0.0.1", port=args.port, access_log=False)
