# Improvement log: baseline → upgrade

The strategy is in PLAN §7.6 and decision D22. Each component starts with a cheap baseline. It is upgraded to an LLM call only if its metric is below the threshold set in advance. Every upgrade that was tried has an entry here, whether it was kept or rejected. The numbers come from `eval/reports/history.csv` (`python -m eval.compare RUN_A RUN_B`).

## Summary

| ID | Component | Baseline metric | Upgrade | Upgraded metric | Wins/losses | Extra cost per turn | Decision |
|---|---|---|---|---|---|---|---|
| — | (no runs yet) | | | | | | |

## Entry template

```
## Ux <component>: <baseline> → <upgrade>   (<date>, runs <A> → <B>, prompt <prompt_version>)
Trigger:   <metric> = <value>, threshold <rule from PLAN §7.6>
Change:    <what changed, behind which flag>
Result:    <metric> <before> → <after>; wins/losses <w>/<l>, McNemar p=<p>, Δ CI [<lo>, <hi>]
Cost:      +<n> LLM calls, +<tokens> tokens/turn, +<ms> ms, RPD impact
Decision:  KEEP | REJECT. Reason: <one or two sentences for the demo>
```
