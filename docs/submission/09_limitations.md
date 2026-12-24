# 9. Limitations and next steps

## 9.1 Known limitations

| Area | Limitation | Size | Mitigation today |
|---|---|---|---|
| Safety | Not a clinical tool; cannot prove zero missed crises | Held-out 22/22, lower bound 0.85 | 4 layers can only raise risk; regex catches explicit cases with Gemini down |
| Safety | Over-caution on some harmless messages | 1/126 frozen; "I feel like a failure" got the crisis template once | Errs toward safety |
| Safety | The analyzer's label on suicide *information* questions drifts between prompt versions (ci20) | 1 message | Regex catches it every time |
| Output | Output check misses some leak and off-scope replies, and blocks some safe ones | 27/30 blocked, 4/24 safe wrongly blocked | Ids validated in code; NeMo needs semantic agreement |
| Retrieval | "Nothing found" is weak | 3/8 unanswerable caught | Composer flag + "closest general guidance" line (D58) |
| Retrieval | recall@4 is about 0.35 | Ceiling 0.63 with 4 slots | hit@4 0.953; the reply cites the 4 best pages |
| Facts | A second event in one message is sometimes missed | Priya cancellation saved in about 70% of runs | User can review and delete in My data |
| Facts | Scores after D56 are optimistic | Rules written after seeing the gold errors | Over-merge audit on other data: 0 wrong merges |
| Replies | Sometimes long | 8/28 over 150 visible words | Prompt limit on prose |
| Evaluation | Gold sets are small and model-labelled; the LLM judge is not validated | n = 15 to 365 | Frozen with checksums; human spot-checks listed |
| Privacy | Two stores cannot be deleted atomically; Chroma compacts later | | Vectors deleted first, then one SQLite transaction |
| Privacy | Gemini free tier may use prompts | | Synthetic data only; use a paid key before real users |
| Cost | No prompt cache | Prefix about 1.5k tokens, below the 4,096 minimum | Cached tokens are logged anyway |
| Scope | India-first contacts, English, text only, not deployed | | Generic contact list for other countries |
| Docs | Screenshots predate the Observability / Approaches tab names | | |

## 9.2 Next steps

```mermaid
quadrantChart
    title Next steps, value vs effort
    x-axis Low effort --> High effort
    y-axis Low value --> High value
    quadrant-1 Plan
    quadrant-2 Do first
    quadrant-3 Later
    quadrant-4 Maybe
    Human spot-check of gold sets: [0.3, 0.9]
    Paid key and rate-limit queue: [0.2, 0.8]
    Bigger held-out crisis set: [0.5, 0.85]
    Hosted reranker: [0.55, 0.6]
    Bigger unanswerable set: [0.35, 0.55]
    Teach semantic check the NeMo catches: [0.65, 0.35]
    Hosted deployment and auth hardening: [0.75, 0.7]
    Fresh screenshots: [0.1, 0.4]
```

| Step | Why |
|---|---|
| Human spot-check of the gold sets, then judge calibration (kappa ≥ 0.6) | Every metric rests on model-written labels |
| Larger held-out crisis set | Narrows the 0.85 lower bound |
| Paid key, rate-limit-aware queue | Required before real health data |
| Hosted or GPU reranker | Bake-off: +0.06 recall@4, too slow on CPU |
| More unanswerable gold queries | 8 is too few to tune "nothing found" |
| Teach the semantic output check the method offers only NeMo catches | Could drop NeMo's ~2 s per reply |
| Deployment, password reset, rate limits | Bonus requirement; production readiness |
