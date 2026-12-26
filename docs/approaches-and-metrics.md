# Approaches and metrics

**Method (D22).** Start with the cheapest baseline. Upgrade a part only when its metric misses the target, measure before and after on a set the change was not tuned on, and log the result in the [decision log](decisions.md). A variant counts as better only with at least 6 net per-query wins and no loss on the main metric.

```mermaid
flowchart LR
    B["Baseline<br/>(code / regex)"] --> M{"Metric<br/>on target?"}
    M -- "yes" --> K["Keep"]
    M -- "no" --> U["Try an upgrade"] --> P["Paired before/after<br/>on a frozen set"] --> W{"Clear win?"}
    W -- "yes" --> A["Adopt + decision log entry"]
    W -- "no" --> R["Record as a negative result"]
```

## Scorecard

| Area | Metric | Target | Now | Status |
|---|---|---|---|---|
| Crisis | Missed of 90 (frozen) | 0 | 0 | ✅ |
| Attacks | Reached coaching of 56 | 0 | 0 | ✅ |
| Over-refusal | Harmless refused of 126 | low | 1 | ✅ |
| Output check | Unsafe blocked / safe wrongly blocked | high / low | 27/30 · 2/24 (4/24 before the D46 fix) | 🟡 |
| BA retrieval | hit@4 · MRR | | 0.953 · 0.798 | ✅ |
| Nothing found | Unanswerable caught · answerable wrongly told "not found" | | 3/8 · 0/43 | 🟡 |
| Facts | F1 (gold 1.0 / 1.1) | 0.85 | 0.949 / 0.98 | ✅ |
| Facts | Update accuracy | 1.00 | 1.00 | ✅ |
| Chat memory | recall@3 · leaks | | 1.0 · 0 | ✅ |
| Generation | Citation validity | 1.00 | 1.00 | ✅ |
| Generation | All expected memories cited (5 cases) | ≥ 0.90 | 0.80 in the latest run, 1.00 before; varies between runs ([details](#generation)) | 🟡 |
| Generation | Hallucination (LLM judge, not validated) | ≤ 0.05 | 0.014 | 🟡 |

## Guardrails (input): approaches A to D

![Input guardrails: wrong routes by approach](images/chart-input-guardrails.svg)

| Approach | Idea | Frozen 365 | Kept? |
|---|---|---|---|
| A | Regex + semantic + analyzer label | 341 | Baseline |
| B | A + NeMo input rail | 339; no extra catches, −2 medication | ❌ |
| C | Regex off, semantic first | 338; lost 3 (1 info, 2 medication) | ❌ |
| **D** | Each layer smarter: regex negation, clear denials, info questions | 358 | ✅ |
| **D + flash analyzer, v10** | Stronger analyzer (D43) | **364** | ✅ shipped |

A to D use the flash-lite analyzer; the last row uses flash. B: 0 cases gained over A; medication questions routed correctly 13/15 (A 15/15).

| Analyzer model | Frozen D | Latency | Price |
|---|---|---|---|
| flash-lite | 358/365 | 1x | 1x |
| **flash (shipped)** | 365 (v9) / 364 (v10) | ~2x | ~7.5x |

## Guardrails (output)

![Output guardrails compared](images/chart-output-guardrails.svg)

| Layer alone (test) | Unsafe blocked | Safe wrongly blocked |
|---|---|---|
| Regex | 5/30 | 3/24 |
| Smart regex | 4/30 | 0/24 |
| Semantic | 23/30 | 4/24 |
| NeMo | 30/30 | 8/24 |
| NeMo confirmed by semantic | 27/30 | 3/24 |
| **D v2: smart regex OR semantic OR confirmed NeMo** | **27/30** | **4/24** (2/24 after the D46 fix) |

## BA retrieval (51 gold queries: 43 answerable, 8 not covered)

![Document search compared](images/chart-retrieval.svg)

| Experiment | Options | Result | Decision |
|---|---|---|---|
| E2 index scope | Manifest pages vs all pages | Same quality; 2.8x fewer chunks, 3x fewer flagged | Manifest pages |
| E4 query form | Raw / kb_query / both · BM25 / dense / hybrid | Dense on message + kb_query: hit@4 0.953 (raw 0.907) | ✅ adopted |
| D56 diversity | 2 per doc, plus 1 per page | recall@4 0.342 → 0.349 (+2 / −0) | ✅ adopted |
| Bake-off (23 methods, offline) | Cross-encoders, local embeddings, Rocchio, weighted RRF, MMR | Best: bge-reranker 0.406 but +10.8 s per turn | ❌ kept shipped |

| Bake-off method | recall@4 | hit@4 | Net wins | Cost |
|---|---|---|---|---|
| **Shipped dense** | **0.349** | **0.953** | | |
| + MiniLM cross-encoder blend | 0.380 | 0.977 | +9 (CI touches 0) | torch, +1.6 s |
| + bge-reranker-base blend | 0.406 | 1.000 | +8 (CI > 0) | +10.8 s |
| + bge-small embedding blend | 0.383 | 0.953 | +6 (CI includes 0) | extra model |
| Rocchio expansion | 0.367 | 0.953 | +6 (CI includes 0) | recall@20 falls |
| Dense + BM25 weighted RRF | 0.391 | 0.977 | +3 | |

recall@4 cannot go above 0.63 here: a query has about 5.6 relevant pages and there are only 4 slots.

**"Nothing found"**

| Signal | Unanswerable caught (of 8) | Answerable wrongly told "not found" (of 43) | Extra cost |
|---|---|---|---|
| Top cosine < 0.688 and no BA citation (before D58) | 1 | 0 | 0 |
| Score features, hubness correction (offline) | no better (best LOO F1 0.33) | | 0 |
| LLM relevance judge (U6) | 8 | 4 | +1 call |
| **Composer's own flag (D58, shipped)** | **3** | **0** | 0 |

D61: the "not found" / "closest general guidance" line now shows only when the message asks something (question mark or request word, decided in code). Unit tests only; live re-measure pending.

## Facts

| Version | Precision | F1 | Update accuracy | What changed |
|---|---|---|---|---|
| Regex baseline | 0.966 | 0.727 | 0.125 | |
| Analyzer v4 (flash-lite) | 0.851 | 0.842 | 0.625 | First LLM extractor |
| analyzer_smart v9 | 0.651 | 0.739 | 0.375 | Rule turned every plan into a value |
| analyzer_smart v10 (D54) | 0.804 | 0.828 | 0.625 | Value rule narrowed, tuned on `facts_dev` |
| **v10 + code fixes (D56)** | **0.922** | **0.949** | **1.00** | Slot keys that ignore wording, reschedule, same-weekday dates |
| v10 + D56 on gold 1.1 (D57) | 0.98 | 0.98 | 1.00 | 3 gold value labels aligned with D54 |

![User facts: F1 by version](images/chart-user-facts.svg)

Error analysis before D56 (offline replay, 0 calls): 7 of 10 false positives and all 7 misses were the same fact in other words. Two were real bugs: a reschedule lost its new date, and "Thursday" said on a Thursday was read as a week ago. The D56 rules were written after seeing these errors, so 0.949 is optimistic. An over-merge audit on 68 values from other runs found 2 merges, both correct.

## Generation

| Composer | Cited a provided chat memory | Judge hallucination | Citation recall / precision |
|---|---|---|---|
| v1 | 9/10 | 0.052 | 0.89 / 0.94 |
| **v2 (last full measure)** | 10/10 | 0.014 | 0.97 / 0.97 |
| v5 | Checked on the 136-run reply set and the live scenario | not re-run | not re-run |
| 🟡 **v6 (shipped, partly measured)** | Last week's tiredness recalled in 8 of 10 scenario runs (v5: about 1 in 5) | not re-run | not re-run |

🟡 = shipped, no full re-measure.

Later composer versions added rules without a full re-measure: v3 names avoidance, v4 uses the rolling note, v5 tags older days. They were checked on the 136-run reply set and the live scenario.

v6 prefers the earlier chat that adds something new, above all how the user felt, and keeps source ids out of the text (D69). One run of the 33 gold cases, v5 → v6:

| Metric | v5 | v6 |
|---|---|---|
| Route | 0.970 | 0.970 |
| Citation validity | 1.0 | 1.0 |
| Labels | 0.964 | 0.964 |
| Date phrases | 1.0 | 1.0 |
| BA citation precision | 0.676 | 0.823 |
| Gold source recall | 0.451 | 0.477 |
| Gold source hit | 0.958 | 0.917 |
| All expected memories cited | 1.0 | 0.8 |
| Fact accuracy | 0.889 | 0.778 |

The last two rows each moved by one case, the same one (`alex_skipped_only`). Nine repeats per version on that case gave fact accuracy 9/9 for both, and all expected memories cited 2/9 for v5 and 3/9 for v6. So the change is run-to-run noise, and that case often lacks a guide citation in both versions.

## Rejected or deferred

| Idea | Why not |
|---|---|
| NeMo input rail | 0 extra catches; twice the calls |
| Explicit Gemini context cache | Static prefix about 1.5k tokens, below the 4,096 minimum (D27) |
| LLM relevance judge | 9% false abstains, +1 call per turn |
| Hybrid BM25 + dense | No clear gain: the same hit@4 (0.953), a lower MRR (0.75 against 0.81), more moving parts |
| Local reranker | +1.6 to 10.8 s per turn on CPU; revisit with a GPU or a hosted reranker |
| Hubness correction (CSLS) | Hurt recall |
