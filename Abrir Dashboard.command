#!/bin/zsh
set -e
cd -- "${0:A:h}"
if ! [[ -x .venv/bin/python ]]; then
    python3 -m venv .venv
fi
if ! .venv/bin/python -c 'import fastapi, uvicorn, openpyxl, multipart, google.auth, requests' >/dev/null 2>&1; then
    .venv/bin/python -m pip install -r requirements.txt
fi
if /usr/bin/curl -fsS http://127.0.0.1:8765/api/v1/health >/dev/null 2>&1; then
    /usr/bin/open http://127.0.0.1:8765
    exit
fi
(
    for attempt in {1..30}; do
        if /usr/bin/curl -fsS http://127.0.0.1:8765/api/v1/health >/dev/null 2>&1; then
            /usr/bin/open http://127.0.0.1:8765
            break
        fi
        sleep 0.4
    done
) &
exec .venv/bin/python -m openbank
