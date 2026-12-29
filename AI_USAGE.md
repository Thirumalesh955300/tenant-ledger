# AI usage

**Tool:** Claude (Claude Sonnet 5.6).

**Prompt:** the full take-home brief, followed by "give me answer".

**Who did what:** Claude chose the design and wrote the code, tests, documents and commits.

**Alternatives Claude set aside** (its own choices, not corrections by me):
- Float or JSON-number amounts: rejected for decimal strings stored as integer minor units.
- A stored balance column: rejected, balances are derived from entries.
- Dropping look-alike transactions: rejected, they are flagged.
- Blocking overdrafts: rejected, it would refuse true custodian records.

**My review and corrections:** none yet.
