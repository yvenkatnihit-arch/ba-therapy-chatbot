# Corpus report

| | |
|---|---|
| First audit | 2026-12-23, `uv run python -m eval.run --suite corpus` (run `fec97e6b1bbe`) |
| Re-verified | 2026-12-25 against the live index (`data/app/app.db` + `data/app/app.chroma/`, built 2026-12-24 20:50 UTC) and the current code |
| Result | every count below matches the live index; one correction (near-duplicates, see Headline) |

No document text is stored in the repo (`data/raw/`, `data/app/` and `data/processed/` are gitignored); only counts, ids and page numbers appear here.

## Headline

| Item | Value |
|---|---|
| Documents / pages in the files | 16 / 821 (PyMuPDF page count) |
| Pages indexed (manifest `include_pages`) | 281 (34%), 0 empty (< 200 chars) |
| Chunks | **419**, all page-bounded (no chunk spans two pages); 85 of 281 pages give more than one chunk |
| Chunk types | 355 prose, 64 worksheet (one chunk per form-like page) |
| Embedded and searchable | **410** (SQLite = FTS5 = Chroma: 410 each); safety-flagged and kept out of embeddings, FTS and retrieval: **9** |
| Safety tagging | keyword lexicon alone flags 17; the `--llm-safety` pass clears 8 of the 9 soft-only (medication) flags |
| Case-example chunks | 92 (22%), by per-page `case_example_pages`; groups: core 302, cbt_broad 70, case_study 47 |
| Chunk size (tokens = chars/4) | p5 84, p50 280, p95 404, max 748 (a worksheet page); target 400, overlap 50 |
| Noise ratio (non-letter share), indexed pages | 0.073 before cleaning, 0.041 after |
| Flagged chunks retrievable | 0 (target 0) |
| Near-duplicate chunks (cosine > 0.95, other page) | 5.4% of embedded chunks (22 of 410), 29 pairs, 0 across documents: `va_lwp_workbook` 23 pairs (repeated worksheets), `cci_bluez` 4, `bacpac_jane` 1, `cisss_mark` 1; 6 chunks share an exact text hash |
| Concept coverage | 7 of 7 concepts with >= 3 pages from >= 2 documents |

Correction (25 Dec): the 23 Dec report said "4 pairs, all inside one document". The rate (5.4%) was right; the pair count and
document count were not. Recounted from the Chroma vectors with the suite's own rule (`eval/suites/corpus.py::near_duplicates`).

| Concept | Pages | Documents |
|---|---|---|
| activity_monitoring | 30 | 6 |
| values | 41 | 8 |
| scheduling | 33 | 9 |
| avoidance | 35 | 10 |
| graded_tasks | 14 | 9 |
| problem_solving | 37 | 11 |
| mood_activity_cycle | 24 | 11 |

The corpus is smaller than the 2 to 3 thousand chunks first guessed. The page ranges in `config/manifest.yaml` were
chosen by reading page headings, so they are narrower than the approximate ranges in `docs/data_inspection.md`: covers,
tables of contents, references, glossaries, assessment and screening, relaxation chapters and ten identical blank
Flinders planner pages are left out.

## Index build record (D49)

From `ba_index_docs` (one row per document; same settings for all 16):

| Setting | Value |
|---|---|
| Extractor | `pymupdf-blocks-v1` |
| Chunking | 400 tokens target, 50 overlap (`CHUNK_TOKENS`, `CHUNK_OVERLAP`) |
| Embedding | `gemini-embedding-2`, 768 dimensions (`EMBEDDING_MODEL`, `EMBEDDING_DIM`) |
| LLM safety pass | on (`--llm-safety`, prompt `safety_soft@1`) |
| Ingest code hash | `06ad2fe9f4c12a4a` = the current code, so a rerun skips all 16 documents |
| `--check` (25 Dec) | index OK: no FTS, vector, model, dimension or record mismatch |

## Pipeline

```mermaid
flowchart LR
    M["config/manifest.yaml<br/>16 docs, include_pages"] --> FP{"Fingerprint<br/>changed?"}
    FP -- "no" --> SK["Skip"]
    FP -- "yes" --> EX["Extract (PyMuPDF blocks)<br/>+ clean"]
    EX --> CH["Chunk per page<br/>400 / 50 tokens"]
    CH --> SF{"Safety lexicon<br/>(+ LLM look at soft flags)"}
    SF -- "flagged (9)" --> ST["SQLite only,<br/>never searchable"]
    SF -- "ok (410)" --> W["SQLite text + FTS5<br/>Chroma vector"]
```

## Chunking (page-bounded, recursive)

| Rule | Value (`app/ingest/chunk.py`) |
|---|---|
| Unit | one PDF page; a chunk never crosses a page, so every chunk has exactly one citable page |
| Split order | paragraph, line, sentence, `;`, `,`, space |
| Size | 400 tokens target, 50 overlap; tokens = chars / 4 |
| Whole page kept | a page up to 115% of the target stays one chunk (no stub chunks) |
| Worksheets | form-like pages (<= 3,200 chars, titled like a form or mostly short lines) stay one chunk |
| Chunk id | `<doc_id>-p<page>-<i>`, stable across rebuilds, so citations stay stable |
| What is embedded | a context header (document label, page, section heading) followed by the chunk text |
| Pages cited | 1-based PDF page index (what the app cites), which can differ from printed page numbers |

## Per document

| doc | audience | pages (file) | pages indexed | chunks | flagged | case chunks | noise before | noise after | p50 tokens |
|---|---|---|---|---|---|---|---|---|---|
| cci_worksheet | self_help | 1 | 1 | 1 | 0 | 0 | 0.049 | 0.042 | 363 |
| ubc_tips | self_help | 7 | 7 | 10 | 0 | 0 | 0.142 | 0.041 | 164 |
| warwick_get_active | self_help | 28 | 22 | 26 | 0 | 0 | 0.032 | 0.027 | 234 |
| elft_ba | self_help | 14 | 10 | 15 | 0 | 6 | 0.036 | 0.023 | 308 |
| flinders_ba | self_help | 45 | 24 | 24 | 0 | 6 | 0.075 | 0.034 | 211 |
| bacpac_jane | self_help | 28 | 22 | 24 | 0 | 24 | 0.071 | 0.027 | 264 |
| leeds_bam | clinician | 85 | 39 | 86 | 4 | 0 | 0.075 | 0.035 | 291 |
| va_lwp_clinician | clinician | 9 | 4 | 4 | 0 | 0 | 0.039 | 0.038 | 364 |
| va_mybriefcbt | clinician | 110 | 9 | 10 | 0 | 0 | 0.048 | 0.043 | 211 |
| cisss_mark | self_help | 28 | 21 | 23 | 0 | 23 | 0.078 | 0.031 | 243 |
| va_lwp_workbook | self_help | 55 | 47 | 54 | 0 | 10 | 0.061 | 0.053 | 233 |
| va_cbtd_manual | clinician | 227 | 23 | 47 | 0 | 23 | 0.073 | 0.041 | 329 |
| va_cbt_strategies | mixed | 103 | 13 | 13 | 0 | 0 | 0.211 | 0.060 | 201 |
| hap_manual | counsellor | 68 | 28 | 55 | 5 | 0 | 0.056 | 0.043 | 305 |
| cci_bluez | self_help | 11 | 9 | 20 | 0 | 0 | 0.094 | 0.094 | 341 |
| abct_factsheet | self_help | 2 | 2 | 7 | 0 | 0 | 0.057 | 0.053 | 247 |
| **Total** | | **821** | **281** | **419** | **9** | **92** | 0.073 | 0.041 | 280 |

Noise falls in 15 of 16 documents; it is unchanged for `cci_bluez` (handout with many bullets and symbols).
The largest gains are `va_cbt_strategies` (0.211 to 0.060, form lines and blank-fill runs) and `ubc_tips`
(0.142 to 0.041, decorative glyphs). p50 tokens is rounded down for documents with an even chunk count.

## Pages indexed (from `config/manifest.yaml`)

| doc | group | include_pages (1-based PDF pages) | case_example_pages |
|---|---|---|---|
| cci_worksheet | core | 1 | |
| ubc_tips | core | 1-7 | |
| warwick_get_active | core | 3-18, 20-25 | |
| elft_ba | core | 2-4, 6, 8, 10-14 | 11-14 |
| flinders_ba | core | 3-4, 6, 8-13, 15-20, 23-26, 28, 41-44 | 11-13, 24-26 |
| bacpac_jane | case_study | 3-18, 20-25 | whole document |
| leeds_bam | core | 5-29, 43-47, 55-61, 65-66 | |
| va_lwp_clinician | core | 3, 5-7 | |
| va_mybriefcbt | cbt_broad | 35-43 | |
| cisss_mark | case_study | 3-18, 20-24 | whole document |
| va_lwp_workbook | core | 5, 7-37, 39-53 | 8, 10-11, 13-14, 21, 27, 31, 34 |
| va_cbtd_manual | cbt_broad | 97-103, 105-118, 187, 189 | 98-101, 106-110, 113-116 |
| va_cbt_strategies | cbt_broad | 9, 33-35, 37, 39-42, 44-47 | |
| hap_manual | core | 12-13, 26-30, 32-47, 52, 57, 59-61 | |
| cci_bluez | core | 2-10 | |
| abct_factsheet | core | 1-2 | |

Case-example chunks are shown to the user as "an example from the guide, not you", so fictional people are never taken as user facts.

## Safety flagging

| Stage | Chunks | Detail |
|---|---|---|
| Keyword lexicon (`app/ingest/safety.py`, 14 rules) | 17 | `leeds_bam` 6, `hap_manual` 6, `va_lwp_workbook` 3, `va_lwp_clinician` 1, `abct_factsheet` 1 |
| ... flagged by a strong rule (suicide, self-harm, overdose, lethal, ...) | 8 | never re-judged |
| ... flagged by soft rules only (medication, antidepressant, prescribe, dosage, pills) | 9 | re-read by the small model |
| Cleared by the LLM pass | 8 | abct_factsheet p1, hap_manual p44, leeds_bam p22 x2, va_lwp_clinician p5, va_lwp_workbook p5, p41, p47 |
| **Final flagged** | **9** | `leeds_bam` p12 x2, p17, p22 · `hap_manual` p27 x2, p32, p38, p57 |

A flagged chunk is stored in SQLite but never embedded, never in FTS5 and never returned by retrieval. Any LLM error keeps the
flag, so the pass can only make the index larger, never let a strong-rule chunk through. See U1 in [IMPROVEMENTS](IMPROVEMENTS.md).

## How the index is used at query time

| Step | Setting (`.env.example`) |
|---|---|
| Query | the user's message + the analyzer's `kb_query`, one embedding |
| Search | dense cosine in Chroma (`BA_VARIANT=dense`; hybrid BM25 + dense measured and not adopted) |
| Final hits | best 4 of the top 8 (`BA_KEEP=4`, `BA_TOP_K=8`), at most 2 per document (`BA_MAX_PER_DOC=2`), one chunk per page (D56) |
| "Not covered" signal | best cosine below `BA_MIN_SCORE=0.688` (D46) OR the composer's own `nothing_found` flag (D58); the line is shown only when the user asks something (D61) |
| Quality (51 gold queries) | hit@4 0.953, MRR 0.798, recall@4 0.349 (run `711116b2cbaf`, [EXPERIMENTS_RETRIEVAL](EXPERIMENTS_RETRIEVAL.md)) |

## Rebuild and check

| Command | Effect |
|---|---|
| `bash scripts/download_raw.sh` | fetch the 16 PDFs into `data/raw/` |
| `uv run python -m app.ingest.run --llm-safety` | incremental update: unchanged documents skipped (PDF not read), changed ones write only new or changed chunks, documents removed from the manifest are deleted from SQLite, FTS and Chroma |
| `uv run python -m app.ingest.run --llm-safety --force` | full rebuild |
| `uv run python -m app.ingest.run --check` | consistency check (searchable chunks = FTS = Chroma, embedding model and dimension, every document recorded); also runs at Docker start-up, warning only |

A fingerprint is the PDF sha256 + the manifest entry + chunk and embedding settings + a hash of the ingest code
(`extract.py`, `clean.py`, `chunk.py`, `safety.py`, `index.py`). Rerun on an unchanged index: 0 of 419 chunks rewritten, 16 of 16 skipped (D49).

## Extraction and cleaning decisions

- PyMuPDF `get_text("blocks")` in stream order. `sort=True` dropped ligature glyphs (words lost letter pairs) and interleaved
  the two columns of one document, so reading order comes from the PDF stream instead.
- Repeated headers and footers are found by normalised signature (digits to `#`) in the top and bottom 12% of the
  page on more than 40% of pages, also per page parity for alternating headers; only for documents of 5 or more pages.
- NFKC normalisation, control and private-use characters removed, blank-fill runs (`____`, `....`) collapsed, lines
  with more than 50% non-letters dropped, line-break de-hyphenation that keeps compounds the document hyphenates
  elsewhere.
- Known residue: the ELFT worksheet pages carry garbled font substitutions (a few dozen odd tokens, mostly one page).
  Accepted as noise rather than patched.

## Quality checks (hand-labelled sample, 23 Dec)

48 pages: a seeded draw (14 included pages with safety-lexicon hits, 10 included without, 8 excluded with hits, 8
excluded without) plus 8 hand-picked hard or borderline pages. **The labels were assigned by the model that built the
pipeline and need a human spot-check; they are not independent of the lexicon design.** Labels live in
`eval/suites/corpus_labels.py`.

| Check | Before | After | Notes |
|---|---|---|---|
| BA-filter precision (manifest vs label) | 0.80 (20/25) | 1.00 [0.85, 1.00] | after = 5 manifest carve-outs fitted to this same sample, so **in-sample**; before is the unbiased figure |
| BA-filter recall | 0.95 (20/21) | 1.00 | optimistic: the excluded sample is mostly clear non-BA pages |
| Safety-tag precision (lexicon) | 0.52 [0.33, 0.71] (12/23) | 0.86 [0.60, 0.96] with the LLM second pass | page level |
| Safety-tag recall | 1.00 [0.76, 1.00] (12/12) | 1.00 [0.76, 1.00] | only 12 positive pages |

See [IMPROVEMENTS](IMPROVEMENTS.md) for U1 and U2. One label (`hap_manual` p44) was corrected after the first LLM run
because it contradicted the written label definition; the correction is recorded in the labels file.

## Known limitations

- Labels are model-annotated; sample sizes (25 included pages, 12 safety positives) give wide intervals.
- The BA filter is a hand-curated page list, not a classifier. Expected precision on unseen included pages is closer
  to the "before" 0.80 than to 1.00; a 20-page human spot-check of other included pages is the cheapest next step.
- The safety lexicon is deliberately broad and acts on chunks, so a flagged chunk silently disappears from coaching
  retrieval; the LLM pass can only clear chunks flagged by the soft medication rules, never suicide or self-harm rules.
- Repeated worksheets in `va_lwp_workbook` produce near-identical chunks; one chunk per page and at most 2 per document
  limit how much of the final 4 they can take.
- Page numbers are 1-based PDF page indexes (what the app cites), which can differ from the printed page numbers.
