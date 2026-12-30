# AI usage

**Tool:** Claude (Claude Sonnet 5.6).

**Prompt:** the full take-home brief, followed by "give me answer".

**Who did what:** Claude chose the design and wrote the code, tests, documents and commits.

**Alternatives Claude set aside** (its own choices, not corrections by me):
- Float or JSON-number amounts: rejected for decimal strings stored as integer minor units.
- A stored balance column: rejected, balances are derived from entries.
- Dropping look-alike transactions: rejected, they are flagged.
- Blocking overdrafts: rejected, it would refuse true custodian records.

**After the 1-hour limit:** GitHub Copilot reviewed the project. I kept its
  tzdata dependency (needed on Windows). With Claude's help, I rejected its
  pagination change and test: the test also passed on the old code.
