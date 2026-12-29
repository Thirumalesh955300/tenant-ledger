import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import db
from app.admin import create_key
from app.main import app


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "test.db"))
    keys = {name: {"X-API-Key": create_key(firm, name, role)} for name, firm, role in [
        ("alice", "Northbridge", "write"), ("rita", "Northbridge", "read"),
        ("sam", "Northbridge", "support"), ("eve", "Other", "write")]}
    with TestClient(app) as client:
        yield client, keys


def row(external_id, **extra):
    return {"external_id": external_id, "type": "deposit", "client_ref": "C-1",
            "amount": "100.00", "currency": "INR", "effective_date": "2026-09-30", **extra}


def load(env, *rows, who="alice"):
    client, keys = env
    response = client.post("/imports", json={"rows": list(rows)}, headers=keys[who])
    assert response.status_code == 200, response.text
    return response.json()


def get(env, url, who="alice"):
    client, keys = env
    return client.get(url, headers=keys[who])


def balance(env, query="", ref="C-1", who="alice"):
    return get(env, f"/clients/{ref}/balance{query}", who).json()["balances"]


def test_bad_rows_do_not_block_good_ones(env):
    out = load(env, row("a"), row("b", amount="-5"), {}, "junk", row("c"))
    assert (out["accepted"], out["rejected"]) == (2, 3)
    assert balance(env) == {"INR": "200.00"}


def test_resend_is_idempotent_and_changed_data_is_a_conflict(env):
    load(env, row("a"))
    assert load(env, row("a"))["duplicate"] == 1
    assert load(env, row("a", amount="999.00"))["conflict"] == 1
    assert balance(env) == {"INR": "100.00"}


def test_lookalike_and_overdraft_are_flagged(env):
    out = load(env, row("a"), row("b"),
               row("w", type="withdrawal", amount="500.00"))["results"]
    assert out[1]["flags"] == ["possible_duplicate"]
    assert out[2]["flags"] == ["negative_balance"]


def test_concurrent_resends_count_once(env):
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: load(env, row("a"), row("b")), range(16)))
    assert sum(r["accepted"] for r in results) == 2
    assert balance(env) == {"INR": "200.00"}


def test_concurrent_reversals_apply_once(env):
    txn = load(env, row("a"))["results"][0]["transaction_id"]
    client, keys = env
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: client.post(
            f"/transactions/{txn}/reversal", json={"reason": "typo"},
            headers=keys["alice"]).status_code, range(8)))
    assert sorted(codes) == [201] + [409] * 7
    assert balance(env) == {"INR": "0.00"}


def test_firms_are_isolated(env):
    txn = load(env, row("a"))["results"][0]["transaction_id"]
    client, keys = env
    for url in ("balance", "summary", "transactions"):
        assert get(env, f"/clients/C-1/{url}", "eve").status_code == 404
    assert client.post(f"/transactions/{txn}/reversal", json={"reason": "steal"},
                       headers=keys["eve"]).status_code == 404
    assert get(env, "/audit", "eve").json() == []
    # The same identifiers in another firm are independent.
    assert load(env, row("a", amount="7.00"), who="eve")["accepted"] == 1
    assert balance(env, who="eve") == {"INR": "7.00"}
    assert balance(env) == {"INR": "100.00"}


def test_roles(env):
    client, keys = env
    load(env, row("a"))
    for who in ("rita", "sam"):
        assert client.post("/imports", json={"rows": [row("z")]},
                           headers=keys[who]).status_code == 403
    assert get(env, "/clients/C-1/balance", "sam").status_code == 403
    seen = get(env, "/support/clients/C-1", "sam").json()
    assert set(seen) == {"client_ref", "last_activity", "currencies"}
    assert client.get("/audit", headers={"X-API-Key": "nope"}).status_code == 401


def test_as_of_and_known_at_after_a_correction(env):
    txn = load(env, row("a"), row("later", effective_date="2026-10-01"))["results"][0]["transaction_id"]
    believed = get(env, "/clients/C-1/transactions").json()["items"][-1]["created_at"]
    client, keys = env
    client.post(f"/transactions/{txn}/reversal", json={"reason": "wrong client"},
                headers=keys["alice"])
    assert balance(env, "?as_of=2026-09-30") == {"INR": "0.00"}
    then = client.get("/clients/C-1/balance", headers=keys["alice"],
                      params={"as_of": "2026-09-30", "known_at": believed}).json()
    assert then["balances"] == {"INR": "100.00"}
    log = get(env, "/audit").json()
    assert [e["actor"] for e in log if e["action"] == "reverse"] == ["alice"]


def test_transfer_and_summary(env):
    load(env, row("a"),
         row("f", type="fee", amount="2.50"),
         row("t", type="transfer", to_client_ref="C-2", amount="30.00"))
    assert balance(env) == {"INR": "67.50"}
    assert balance(env, ref="C-2") == {"INR": "30.00"}
    assert get(env, "/clients/C-1/summary").json() == [{
        "month": "2026-09", "currency": "INR", "inflows": "100.00",
        "outflows": "30.00", "fees": "2.50", "net_change": "67.50"}]


def test_history_cannot_be_rewritten(env):
    load(env, row("a"))
    conn = sqlite3.connect(db.path())
    for sql in ("UPDATE entries SET delta=1", "DELETE FROM transactions",
                "DELETE FROM audit_log"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    conn.close()


def test_csv_import_and_export(env):
    client, keys = env
    text = ("external_id,type,client_ref,to_client_ref,amount,currency,effective_date\n"
            "a,deposit,C-1,,10.00,USD,2026-01-05\n"
            "b,deposit,C-1,,,USD,2026-01-05\n")
    out = client.post("/imports", content=text.encode("utf-8-sig"),
                      headers={**keys["alice"], "content-type": "text/csv"}).json()
    assert (out["accepted"], out["rejected"]) == (1, 1)
    export = get(env, "/clients/C-1/transactions?format=csv")
    assert "a,deposit,deposit,USD" in export.text
