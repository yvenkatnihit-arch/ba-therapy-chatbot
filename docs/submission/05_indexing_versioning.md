# 5. Indexing and versioning

## 5.1 Building the BA index (incremental, D49)

```mermaid
flowchart LR
    D["download_raw.sh<br/>16 public PDFs"] --> MF["config manifest<br/>doc id, label, source URL, pages"]
    MF --> FP{"Fingerprint changed?<br/>PDF sha256 + manifest entry +<br/>chunk/embedding settings + ingest code hash"}
    FP -- "no" --> SK["Skip (PDF not read)"]
    FP -- "yes" --> EX["Extract + clean pages"]
    EX --> CH["Chunk: ~400 tokens, 50 overlap,<br/>never across a page; worksheets 1 per page"]
    CH --> SF{"Safety tag<br/>suicide risk / dosage text"}
    SF -- "flagged" --> ST["Stored, never embedded or retrieved"]
    SF -- "ok" --> W["Write only new/changed chunks<br/>SQLite text + FTS5 · Chroma vectors"]
    W --> REC["ba_index_docs record"]
    REC --> CK["--check: SQLite = FTS = Chroma,<br/>embedding model + dimension"]
```

| Command | Effect |
|---|---|
| `uv run python -m app.ingest.run --llm-safety` | Incremental update: unchanged documents are skipped and removed ones are deleted everywhere |
| `... --force` | Full rebuild |
| `... --check` | Consistency check (also runs at Docker start-up, as a warning only) |

The chunk id is tied to its page, so citations stay stable across rebuilds. The current index has 16 documents and 419 chunks. A re-run with no changes rewrites 0 chunks.

## 5.2 What is versioned

| Thing | Version now | Where the version lives | Guard |
|---|---|---|---|
| Analyzer prompt (shipped) | `analyzer_smart` v10 | Front matter of `prompts/*.md`; the version and a hash of the text are logged on each call | Tests: the hash follows the text, no user data in the prompt |
| Composer prompt | v5 | same | same |
| Summary prompt | v2 | same | same |
| Judge prompt | v1 | same | same |
| Measurement sets | journey 1.1 · output 1.0 · retrieval 1.0 · generation 1.0 · facts 1.1 · memory 1.0 | `eval/data/FROZEN.yaml` (sha256 + change note) | `test_frozen_sets.py` fails on any unrecorded edit |
| BA index | One fingerprint per document | `ba_index_docs` | `--check` |
| Database schema | New columns added in place; one-time data migrations recorded | `migrations` table (for example `d56_rekey_slots`) | Unit tests on an old-schema DB |
| Models | `.env` + `config/models.yaml` | Logged in `llm_calls` | No model id in code |
| Eval runs | One folder per run (`eval/reports/<time>_<hash>/`) | `eval/reports/history.csv` | Approaches and Observability tabs read it |

```mermaid
flowchart LR
    E["Edit a prompt"] --> B["Bump version"] --> T["Measure on the frozen set"] --> H["history.csv row<br/>+ report folder"] --> DEC["DECISIONS row"]
```

Frozen sets measure, they never tune. Tuning uses separate sets (`journey_dev.yaml`, `facts_dev.yaml`, the output dev split).
