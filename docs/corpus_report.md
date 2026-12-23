# Corpus report

Date 2026-12-23. Source: `uv run python -m eval.run --suite corpus` (run `fec97e6b1bbe`) plus the per-document counts
below. No document text is stored in the repo (`data/` is gitignored); only counts, ids and short phrases appear here.

## Headline

| Item | Value |
|---|---|
| Documents / pages in the files | 16 / 821 |
| Pages indexed (manifest `include_pages`) | 281 (34%), 0 empty (< 200 chars) |
| Chunks | 419 (the keyword lexicon alone would flag 17; the optional LLM pass clears 8 of them) |
| Embedded and searchable | 410; safety-flagged and kept out of embeddings, FTS and retrieval: 9 |
| Case-example chunks | 92 (22%), by per-page `case_example_pages`; groups: core 302, cbt_broad 70, case_study 47 |
| Chunk size (tokens = chars/4) | p5 84, p50 280, p95 404 (target 400, overlap 50) |
| Noise ratio (non-letter share), indexed pages | 0.073 before cleaning, 0.041 after |
| Flagged chunks retrievable | 0 (target 0) |
| Near-duplicate chunks (cosine > 0.95, other page) | 5.4% of embedded chunks: 4 pairs, all inside one document (repeated blank forms or case templates); no cross-document duplicates; 6 chunks share an exact text hash |
| Concept coverage | 7 of 7 concepts with >= 3 pages from >= 2 documents |

The corpus is smaller than the 2 to 3 thousand chunks first guessed. The page ranges in `config/manifest.yaml` were
chosen by reading page headings, so they are narrower than the approximate ranges in `docs/data_inspection.md`: covers,
tables of contents, references, glossaries, assessment and screening, relaxation chapters and ten identical blank
Flinders planner pages are left out.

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

Noise falls in 15 of 16 documents; it is unchanged for `cci_bluez` (handout with many bullets and symbols).
The largest gains are `va_cbt_strategies` (0.211 to 0.060, form lines and blank-fill runs) and `ubc_tips`
(0.142 to 0.041, decorative glyphs). The "flagged" column is the final state after the optional LLM pass; with
the keyword lexicon alone 17 chunks are flagged (`leeds_bam` 6, `hap_manual` 6, `va_lwp_workbook` 3, `va_lwp_clinician` 1,
`abct_factsheet` 1).

## Extraction and cleaning decisions

- PyMuPDF `get_text("blocks")` in stream order. `sort=True` dropped ligature glyphs (words such as "positive" lost
  the "ti") and interleaved the two columns of one document, so reading order comes from the PDF stream instead.
- Repeated headers and footers are found by normalised signature (digits to `#`) in the top and bottom 12% of the
  page on more than 40% of pages, also per page parity for alternating headers; only for documents of 5 or more pages.
- NFKC normalisation, control and private-use characters removed, blank-fill runs (`____`, `....`) collapsed, lines
  with more than 50% non-letters dropped, line-break de-hyphenation that keeps compounds the document hyphenates
  elsewhere.
- Known residue: the ELFT worksheet pages carry garbled font substitutions (a few dozen odd tokens, mostly one page).
  Accepted as noise rather than patched.

## Quality checks (hand-labelled sample)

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

See `docs/IMPROVEMENTS_RETRIEVAL.md` for U1 and U2. One label (`hap_manual` p44) was corrected after the first LLM run
because it contradicted the written label definition; the correction is recorded in the labels file.

## Known limitations

- Labels are model-annotated; sample sizes (25 included pages, 12 safety positives) give wide intervals.
- The BA filter is a hand-curated page list, not a classifier. Expected precision on unseen included pages is closer
  to the "before" 0.80 than to 1.00; a 20-page human spot-check of other included pages is the cheapest next step.
- The safety lexicon is deliberately broad and acts on chunks, so a flagged chunk silently disappears from coaching
  retrieval; the LLM pass can only clear chunks flagged by the soft medication rules, never suicide or self-harm rules.
- Page numbers are 1-based PDF page indexes (what the app cites), which can differ from the printed page numbers.
