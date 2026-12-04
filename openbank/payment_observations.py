"""Read deduplicated last-payment observations by real payment date."""
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile

from . import reconciliation, store
from .imports import ImportError, normalize

router = APIRouter(prefix="/api/v1/payment-observations")


@router.get("/daily")
def daily(start: Optional[date] = None, end: Optional[date] = None, cut: Optional[str] = None,
          dpd: Optional[str] = None, report: Optional[str] = None):
    if start and end and start > end:
        raise HTTPException(422, "La fecha inicial debe ser anterior o igual a la final.")
    with store.connection() as db:
        accounts = None
        if dpd:
            label = normalize(dpd).replace("_", "")
            accounts = {account for account, bucket in reconciliation.cut_accounts(db, cut, report).items()
                        if normalize(bucket).replace("_", "") == label}
        result = store.observed_payments_summary(db, start.isoformat() if start else None,
                                                 end.isoformat() if end else None, include_daily=True, accounts=accounts)
    if dpd:
        result.update(cut=cut, dpd=dpd, accounts=len(accounts))
    return result

@router.post("/reconciliation/import")
def import_reconciliation(request: Request, file: UploadFile = File(...)):
    if request.headers.get("origin") not in (None, "http://127.0.0.1:8765", "http://localhost:8765"):
        raise HTTPException(403, "La importación se inicia desde el dashboard local.")
    filename = Path(file.filename or "archivo").name[:300]
    try:
        with open(file.file.fileno(), "rb", closefd=False) as stream:
            rows = reconciliation.read_file(filename, stream)
        return reconciliation.persist(filename, rows)
    except ImportError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/reconciliation")
def reconciled(cut: Optional[str] = None, dpd: Optional[str] = None, channel: Optional[str] = None,
               start: Optional[date] = None, end: Optional[date] = None, report: Optional[str] = None,
               detail_offset: Optional[int] = Query(None, ge=0), account_search: str = Query("", max_length=300)):
    if start and end and start > end:
        raise HTTPException(422, "La fecha inicial debe ser anterior o igual a la final.")
    with store.connection() as db:
        return reconciliation.summary(db, cut, dpd, channel, start.isoformat() if start else None,
                                      end.isoformat() if end else None, report, detail_offset, account_search)
