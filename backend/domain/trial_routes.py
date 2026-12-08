"""Send path-aware trial throws to the comparison worker and view their results."""
from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import patch_geometry, sheets, trial_throws

router = APIRouter(prefix="/draws/{code}/patches/{patch}/throws", tags=["Instrumented trial slides"])


@router.post("", status_code=202)
def collect(code: sheets.Code, patch: sheets.Code, data: trial_throws.TestThrow,
            _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return trial_throws.add(conn, sheets.get_draw(conn, code, change=True), patch, data)


@router.get("")
def trials(code: sheets.Code, patch: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        patch_geometry.get(conn, code, patch)
        return {"throws": trial_throws.results(conn, code, patch)}


@router.post("/recheck", status_code=202)
def recheck(code: sheets.Code, patch: sheets.Code, data: trial_throws.Recheck,
            _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return trial_throws.recheck(conn, sheets.get_draw(conn, code, change=True), data.tags)


@router.get("/recheck")
def recheck_status(code: sheets.Code, patch: sheets.Code, tags: list[sheets.Code] = Query(default=[]),
                   _user=Depends(allow())):
    """Read every conclusion back from its original trial record."""
    with transaction() as conn:
        sheets.get_draw(conn, code)
        return trial_throws.read_back(conn, code, patch, tags)


@router.get("/{tag}")
def trial(code: sheets.Code, patch: sheets.Code, tag: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        patch_geometry.get(conn, code, patch)
        row = trial_throws.read_one(conn, code, patch, tag)
        if row is None:
            raise DomainError(404, "Instrumented throw not found for this patch")
        return row
