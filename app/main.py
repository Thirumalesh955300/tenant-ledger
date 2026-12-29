import csv
import hashlib
import io
import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from fastapi.security import APIKeyHeader
from pydantic import AwareDatetime, BaseModel, Field

from . import db, ledger

MAX_BYTES = 2_000_000
MAX_ROWS = 5_000
api_key = APIKeyHeader(name="X-API-Key")


@asynccontextmanager
async def lifespan(_app):
    db.init()
    yield


app = FastAPI(title="Tenant Ledger", lifespan=lifespan)


@app.exception_handler(ledger.NotFound)
def not_found(_request, _exc):
    return JSONResponse({"detail": "not found"}, 404)


@app.exception_handler(ledger.Conflict)
def conflict(_request, exc):
    return JSONResponse({"detail": str(exc)}, 409)


def allow(*roles):
    def dependency(key: str = Security(api_key)) -> ledger.Caller:
        digest = hashlib.sha256(key.encode()).hexdigest()
        with db.connect() as conn:
            row = conn.execute(
                """SELECT k.firm_id, k.actor, k.role, f.tz FROM api_keys k
                   JOIN firms f ON f.id=k.firm_id WHERE key_hash=?""", (digest,)).fetchone()
        if not row:
            raise HTTPException(401, "invalid API key")
        if row["role"] not in roles:
            raise HTTPException(403, "this key is not allowed to do that")
        return ledger.Caller(**dict(row))
    return dependency


writer = allow("write")
reader = allow("read", "write")


def parse_body(body: bytes, content_type: str) -> list:
    try:
        text = body.decode("utf-8-sig")  # spreadsheets often add a BOM
        if content_type.startswith("text/csv"):
            lines = csv.DictReader(io.StringIO(text), strict=True)
            # Blank cells are dropped so they read as missing fields.
            rows = [{k: v for k, v in line.items() if v not in ("", None)} for line in lines]
        else:
            rows = json.loads(text)["rows"]
    except (UnicodeDecodeError, csv.Error, ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(400, 'send CSV (text/csv) or JSON {"rows": [...]}') from None
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS:
        raise HTTPException(400, f"a batch needs 1 to {MAX_ROWS} rows")
    return rows


def run_import(who, rows):
    with db.connect(write=True) as conn:
        return ledger.import_rows(conn, who, rows)


@app.post("/imports")
async def imports(request: Request, who: ledger.Caller = Depends(writer)):
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "batch too large")
    rows = parse_body(bytes(body), request.headers.get("content-type", ""))
    return await run_in_threadpool(run_import, who, rows)


class Reversal(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@app.post("/transactions/{txn_id}/reversal", status_code=201)
def reversal(txn_id: int, body: Reversal, who: ledger.Caller = Depends(writer)):
    with db.connect(write=True) as conn:
        return ledger.reverse(conn, who, txn_id, body.reason)


@app.get("/clients/{client}/balance")
def balance(client: str, as_of: date | None = None, known_at: AwareDatetime | None = None,
            who: ledger.Caller = Depends(reader)):
    cutoff = as_of.isoformat() if as_of else "9999-12-31"
    known = (known_at.astimezone(timezone.utc) if known_at else datetime.now(timezone.utc))
    with db.connect() as conn:
        result = ledger.balances(conn, who, client, cutoff,
                                 known.isoformat(timespec="microseconds"))
    return {"client_ref": client, "as_of": as_of, "known_at": known_at, "balances": result}


@app.get("/clients/{client}/summary")
def summary(client: str, who: ledger.Caller = Depends(reader)):
    with db.connect() as conn:
        return ledger.monthly_summary(conn, who, client)


@app.get("/clients/{client}/transactions")
def transactions(client: str, after_id: int = 0, limit: int = Query(100, ge=1, le=1000),
                 format: str = Query("json", pattern="^(json|csv)$"),
                 who: ledger.Caller = Depends(reader)):
    with db.connect() as conn:
        rows = ledger.history(conn, who, client, after_id, limit)
    next_id = rows[-1]["id"] if len(rows) == limit else None
    if format == "json":
        return {"items": rows, "next_after_id": next_id}
    out = io.StringIO()
    if rows:
        out_csv = csv.DictWriter(out, fieldnames=list(rows[0]))
        out_csv.writeheader()
        out_csv.writerows({**r, "flags": ";".join(r["flags"])} for r in rows)
    headers = {"X-Next-After-Id": str(next_id)} if next_id else {}
    return Response(out.getvalue(), media_type="text/csv", headers=headers)


@app.get("/support/clients/{client}")
def support(client: str, who: ledger.Caller = Depends(allow("support", "write"))):
    with db.connect(write=True) as conn:
        return ledger.support_lookup(conn, who, client)


@app.get("/audit")
def audit_log(after_id: int = 0, limit: int = Query(100, ge=1, le=1000),
              who: ledger.Caller = Depends(reader)):
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT id, at, actor, action, subject, detail FROM audit_log
               WHERE firm_id=? AND id>? ORDER BY id LIMIT ?""",
            (who.firm_id, after_id, limit)).fetchall()
    return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]
