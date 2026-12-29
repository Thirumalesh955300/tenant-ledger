1. Chose: tenant isolation, partial and idempotent import, integer money, append-only history, reversals, audit, as-of balances, summaries.
2. Idempotency is (firm, external_id). Changed data under a used id is a conflict. Look-alikes are flagged, not dropped: they may be real.
3. Overdrafts are flagged, not blocked (we record custodian facts). Flags reflect arrival order, and nothing reviews them yet.
4. Reversals keep the original date, so past balances change. `known_at` shows the old belief (app-server clock; summaries lack it).
5. Risks: isolation relies on `firm_id` in every query (Postgres would add RLS). DB triggers do not stop someone with file or schema access.
6. Skipped: rate limits, key expiry/revocation, TLS, FX conversion, migrations, holding accounts for transfers, failed-auth and read auditing.
7. A client ref can still encode a name: the character rules only discourage it. Lost keys cannot be revoked without direct DB edits.
8. At 100x: SQLite's single writer and large batches holding its lock break first; move to Postgres with a queue and per-client locking.
9. Balances and summaries scan a client's whole history: add monthly rollups. History export needs streaming; audit log needs partitioning.
