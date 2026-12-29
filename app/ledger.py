"""Ledger operations. Every query is scoped by firm_id taken from the API key."""
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .validation import CURRENCIES, Invalid, Row, format_amount, parse_row


@dataclass(frozen=True)
class Caller:
    firm_id: int
    actor: str
    role: str
    tz: str


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def audit(conn, who: Caller, action: str, subject: str, detail: dict) -> None:
    conn.execute(
        "INSERT INTO audit_log(firm_id,at,actor,action,subject,detail) VALUES(?,?,?,?,?,?)",
        (who.firm_id, now(), who.actor, action, subject, json.dumps(detail)))


def _balance(conn, firm_id, client, currency) -> int:
    return conn.execute(
        "SELECT COALESCE(SUM(delta),0) FROM entries WHERE firm_id=? AND client_ref=? AND currency=?",
        (firm_id, client, currency)).fetchone()[0]


def _insert(conn, who, row: Row, legs, flags, reverses_id=None, external_id=None) -> int:
    stamp = now()
    txn_id = conn.execute(
        """INSERT INTO transactions(firm_id,external_id,type,client_ref,to_client_ref,currency,
             amount,effective_date,reverses_id,flags,created_at,created_by)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (who.firm_id, external_id, row.type, row.client_ref, row.to_client_ref, row.currency,
         row.amount, row.effective_date, reverses_id, json.dumps(flags), stamp,
         who.actor)).lastrowid
    for client, category, delta in legs:
        conn.execute(
            """INSERT INTO entries(firm_id,txn_id,client_ref,category,currency,delta,
                 effective_date,created_at) VALUES(?,?,?,?,?,?,?,?)""",
            (who.firm_id, txn_id, client, category, row.currency, delta,
             row.effective_date, stamp))
    return txn_id


def _record(conn, who: Caller, row: Row) -> dict:
    old = conn.execute("SELECT * FROM transactions WHERE firm_id=? AND external_id=?",
                       (who.firm_id, row.external_id)).fetchone()
    if old:
        same = all(old[f] == getattr(row, f) for f in Row.__dataclass_fields__)
        if same:
            return {"status": "duplicate", "transaction_id": old["id"]}
        return {"status": "conflict", "transaction_id": old["id"],
                "error": "external_id already used with different data"}

    flags = []
    # Two identical real payments are possible, so look-alikes are flagged, not dropped.
    if conn.execute(
        """SELECT 1 FROM transactions t WHERE firm_id=? AND client_ref=? AND effective_date=?
           AND amount=? AND type=? AND currency=? AND to_client_ref IS ?
           AND NOT EXISTS (SELECT 1 FROM transactions r
                           WHERE r.firm_id=t.firm_id AND r.reverses_id=t.id)""",
        (who.firm_id, row.client_ref, row.effective_date, row.amount, row.type, row.currency,
         row.to_client_ref)).fetchone():
        flags.append("possible_duplicate")
    if row.amount >= CURRENCIES[row.currency][1]:
        flags.append("large_amount")

    if row.type == "transfer":
        legs = [(row.client_ref, "transfer_out", -row.amount),
                (row.to_client_ref, "transfer_in", row.amount)]
    else:
        sign = 1 if row.type == "deposit" else -1
        legs = [(row.client_ref, row.type, sign * row.amount)]
    # The ledger records what custodians report, so an overdraft is flagged, not refused.
    if legs[0][2] < 0 and _balance(conn, who.firm_id, row.client_ref, row.currency) < row.amount:
        flags.append("negative_balance")

    txn_id = _insert(conn, who, row, legs, flags, external_id=row.external_id)
    audit(conn, who, "create", f"transaction:{txn_id}", {"external_id": row.external_id})
    return {"status": "accepted", "transaction_id": txn_id, "flags": flags}


def import_rows(conn, who: Caller, rows: list) -> dict:
    """Good rows are saved and bad rows reported. The caller's transaction makes the
    batch atomic against crashes, and re-sending it is safe."""
    today = datetime.now(ZoneInfo(who.tz)).date()
    results = []
    for number, data in enumerate(rows, start=1):
        try:
            result = _record(conn, who, parse_row(data, today))
        except Invalid as exc:
            result = {"status": "rejected", "error": str(exc)}
        results.append({"row": number, **result})
    counts = {s: sum(r["status"] == s for r in results)
              for s in ("accepted", "duplicate", "conflict", "rejected")}
    audit(conn, who, "import", "batch", counts)
    return {**counts, "results": results}


def reverse(conn, who: Caller, txn_id: int, reason: str) -> dict:
    """Correct a mistake by adding the opposite entries. Nothing is edited.

    The reversal keeps the original effective date, so balances as of that date become
    right. `known_at` on the balance query still shows what was believed earlier.
    """
    old = conn.execute("SELECT * FROM transactions WHERE firm_id=? AND id=?",
                       (who.firm_id, txn_id)).fetchone()
    if not old:
        raise NotFound
    if old["reverses_id"]:
        raise Conflict("a reversal cannot be reversed; record a new transaction")
    if conn.execute("SELECT 1 FROM transactions WHERE firm_id=? AND reverses_id=?",
                    (who.firm_id, txn_id)).fetchone():
        raise Conflict("transaction is already reversed")
    legs = [(e["client_ref"], e["category"], -e["delta"]) for e in conn.execute(
        "SELECT * FROM entries WHERE firm_id=? AND txn_id=?", (who.firm_id, txn_id))]
    row = Row("", "reversal", old["client_ref"], old["to_client_ref"], old["currency"],
              old["amount"], old["effective_date"])
    new_id = _insert(conn, who, row, legs, [], reverses_id=txn_id)
    audit(conn, who, "reverse", f"transaction:{txn_id}",
          {"reversal_id": new_id, "reason": reason})
    return {"transaction_id": new_id, "reverses_id": txn_id}


def require_client(conn, who: Caller, client: str) -> None:
    # Unknown and other-firm clients look identical, and a typo never reads as zero.
    if not conn.execute("SELECT 1 FROM entries WHERE firm_id=? AND client_ref=? LIMIT 1",
                        (who.firm_id, client)).fetchone():
        raise NotFound


def balances(conn, who: Caller, client: str, as_of: str, known_at: str) -> dict:
    require_client(conn, who, client)
    rows = conn.execute(
        """SELECT currency, SUM(delta) AS total FROM entries
           WHERE firm_id=? AND client_ref=? AND effective_date<=? AND created_at<=?
           GROUP BY currency""", (who.firm_id, client, as_of, known_at))
    return {r["currency"]: format_amount(r["total"], r["currency"]) for r in rows}


def monthly_summary(conn, who: Caller, client: str) -> list:
    require_client(conn, who, client)
    # Reversal entries keep the original category, so they cancel within it.
    rows = conn.execute(
        """SELECT substr(effective_date,1,7) AS month, currency,
             SUM(CASE WHEN category IN ('deposit','transfer_in') THEN delta ELSE 0 END) AS inflows,
             -SUM(CASE WHEN category IN ('withdrawal','transfer_out') THEN delta ELSE 0 END) AS outflows,
             -SUM(CASE WHEN category='fee' THEN delta ELSE 0 END) AS fees,
             SUM(delta) AS net_change
           FROM entries WHERE firm_id=? AND client_ref=?
           GROUP BY month, currency ORDER BY month, currency""", (who.firm_id, client))
    return [{"month": r["month"], "currency": r["currency"],
             **{k: format_amount(r[k], r["currency"])
                for k in ("inflows", "outflows", "fees", "net_change")}} for r in rows]


def history(conn, who: Caller, client: str, after_id: int, limit: int) -> list:
    require_client(conn, who, client)
    rows = conn.execute(
        """SELECT t.id, t.external_id, e.category, t.type, e.currency, e.delta,
                  t.effective_date, t.created_at, t.created_by, t.reverses_id, t.flags
           FROM entries e JOIN transactions t ON t.id=e.txn_id
           WHERE e.firm_id=? AND e.client_ref=? AND t.id>? ORDER BY t.id LIMIT ?""",
        (who.firm_id, client, after_id, limit))
    return [{**{k: r[k] for k in r.keys() if k != "delta"},
             "amount": format_amount(r["delta"], r["currency"]),
             "flags": json.loads(r["flags"])} for r in rows]


def support_lookup(conn, who: Caller, client: str) -> dict:
    """Confirms an account exists and is active. No amounts, no counterparties."""
    require_client(conn, who, client)
    row = conn.execute(
        """SELECT MAX(effective_date) AS last_activity, group_concat(DISTINCT currency) AS ccy
           FROM entries WHERE firm_id=? AND client_ref=?""", (who.firm_id, client)).fetchone()
    audit(conn, who, "support_lookup", f"client:{client}", {})
    return {"client_ref": client, "last_activity": row["last_activity"],
            "currencies": sorted(row["ccy"].split(","))}
