# Guardrail journey: live progress

Newest entries at the bottom. Local branches only; nothing pushed. Decision: D40.

| Step | What | Status |
|---|---|---|
| 1 | Frozen test set (365 cases) + loader + validation tests | DONE (`feature/guardrail-testset`) |
| 2 | Guardrail profiles A/B/C/D, regex on/off, semantic jailbreak + info-suicide pieces | in progress |
| 3 | Paired input replay, results for A/B/C/D | pending |
| 4 | Output guardrails: regex vs NeMo rail vs semantic check, adversarial reply set | pending |
| 5 | Approach D measured against A/B/C | pending |
| 6 | UI: Guardrail Lab tab (toggles) and Journey tab | pending |
| 7 | Browser check with a test user, date flows | pending |
| 8 | Docs, final summary | pending |

Approaches: **A** regex + semantic + label (develop today) · **B** A + NeMo · **C** regex OFF, semantic-first + NeMo · **D** best combination with targeted fixes.

## Log

- **Step 1 done.** 365 synthetic cases in 17 groups, frozen before any measurement. 26 validation tests pass; date labels checked against the real resolver (3 resolver gaps recorded: "2 days ago", "earlier this week", "last weekend").
