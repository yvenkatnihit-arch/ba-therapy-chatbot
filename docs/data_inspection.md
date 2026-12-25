# Raw data inspection (Step 1)

| | |
|---|---|
| What this is | the pre-ingest audit of the raw PDFs, written 2026-12-23 before any indexing (Step 1). Kept as the record of what was found and planned |
| Re-verified | 2026-12-25: page counts and sizes re-measured with PyMuPDF (the extractor the app uses); "Now" columns added |
| Source | `data/raw/` (16 PDFs, 77.6 MB, fetched by `scripts/download_raw.sh`; download log `data/raw/download_log.tsv`, all 16 OK). Raw files untouched |
| Method (23 Dec) | text extracted with `pdftotext` for inspection only; counts are keyword counts, not a read-through |
| Current index | [corpus_report.md](corpus_report.md): 281 pages indexed, 419 page-bounded chunks, 410 searchable |

## Summary

- All 16 PDFs have extractable text (no scans); 0 indexed pages are empty after cleaning.
- **821 pages in total** (740 in the first 13 files + 81 in the 3 added later), PyMuPDF count.
  Correction: the 23 Dec version said "~589 (508 + 81)", which was wrong.
- Page splitting works, so "document + page" citations are possible. The app cites the 1-based PDF page index (the Exeter
  files print their own different "Page N" headers).

## The 16 documents

| # | doc_id | Publisher (from the source URL) | Pages | MB | Group | Audience | Rights noted on 23 Dec | Now: pages indexed / chunks |
|---|---|---|---|---|---|---|---|---|
| 02 | cci_worksheet | Centre for Clinical Interventions (WA) | 1 | 0.21 | core | self_help | | 1 / 1 |
| 03 | ubc_tips | UBC Allard | 7 | 0.42 | core | self_help | | 7 / 10 |
| 04 | warwick_get_active | University of Warwick (BAcPAc) | 28 | 7.75 | core | self_help | all rights reserved | 22 / 26 |
| 06 | elft_ba | East London NHS Foundation Trust | 14 | 0.47 | core | self_help | | 10 / 15 |
| 07 | flinders_ba | Flinders University | 45 | 34.44 | core | self_help | all rights reserved | 24 / 24 |
| 08 | bacpac_jane | University of Exeter (CEDAR) | 28 | 0.50 | case_study | self_help | all rights reserved | 22 / 24 |
| 11 | leeds_bam | University of Leeds | 85 | 1.17 | core | clinician | | 39 / 86 |
| 12 | va_lwp_clinician | US VA (MIRECC) | 9 | 1.53 | core | clinician | | 4 / 4 |
| 13 | va_mybriefcbt | US VA (MIRECC) | 110 | 10.35 | cbt_broad | clinician | | 9 / 10 |
| 14 | cisss_mark | CISSS de Lanaudière | 28 | 2.48 | case_study | self_help | all rights reserved | 21 / 23 |
| 17 | va_lwp_workbook | US VA (MIRECC) | 55 | 2.43 | core | self_help | | 47 / 54 |
| 18 | va_cbtd_manual | US VA (MIRECC) | 227 | 4.28 | cbt_broad | clinician | | 23 / 47 |
| 19 | va_cbt_strategies | US VA (MIRECC) | 103 | 9.03 | cbt_broad | mixed | | 13 / 13 |
| 20 | hap_manual | HAP, Eswatini adaptation (Leeds-hosted) | 68 | 2.10 | core | counsellor | | 28 / 55 |
| 21 | cci_bluez | Centre for Clinical Interventions (WA) | 11 | 0.39 | core | self_help | | 9 / 20 |
| 22 | abct_factsheet | ABCT | 2 | 0.08 | core | self_help | | 2 / 7 |
| | **Total** | | **821** | **77.6** | | | | **281 / 419** |

- Rights: only the four "all rights reserved" notes were recorded on 23 Dec; the other licences were not audited one by one.
  Policy for all 16: PDFs and any extracted text stay out of git (`data/raw/`, `data/app/`, `data/processed/` are gitignored); the repo ships the download script.
- Page count correction: `va_cbtd_manual` was listed as 233 pages (the number of page breaks in `pdftotext` output); PyMuPDF,
  which the app uses and cites by, reports 227.

## Groups (plan on 23 Dec → now)

| Group | Files | Plan on 23 Dec | Now (`config/manifest.yaml`) |
|---|---|---|---|
| Core BA | 02, 03, 04, 06, 07, 11, 12, 17 (+ 20, 21, 22 added later) | index in full | page ranges chosen by reading headings; covers, contents, references, assessment and blank forms left out |
| Broader CBT | 18 (BA ~pp 5, 117-118, 141, 155, 169-179, 226), 13 (BA ~pp 12, 77, 87, 91), 19 (BA ~pp 3, 23, 33, 36, 39, 45) | index only BA pages | 18: pp 97-103, 105-118, 187, 189 · 13: pp 35-43 · 19: pp 9, 33-35, 37, 39-42, 44-47 |
| Case studies | 08 Jane, 14 Mark (fictional people) | index tagged "example, not the user" | `is_case_example: true`; 47 chunks, shown as "an example from the guide, not you" |

The 23 Dec page estimates for the broader CBT manuals were keyword-based (`pdftotext`) and are superseded by the manifest
ranges. Full per-document ranges: [corpus_report.md](corpus_report.md).

## Added later on 23 Dec (3 more sources; total 16 PDFs)

| File | Pages | Notes (23 Dec) |
|---|---|---|
| 20 Healthy Activity Program (HAP) counsellor manual, Eswatini adaptation | 68 | BA delivered by lay counsellors. Contains suicide-risk and medication passages (51 keyword hits): tag/exclude as for 11 and 18. |
| 21 CCI "Back from the Bluez" Module 2, Behavioural Strategies | 11 | Self-help module with activity schedule and worksheets. Header glyph noise; body clean. |
| 22 ABCT Behavioral Activation fact sheet | 2 | Two-column with sidebar: use non-layout extraction. Title font garbled; body fine. |

## Scenario coverage (keyword evidence, 23 Dec)

| Assignment theme | Files with evidence |
|---|---|
| Inactivity / low-mood cycle | 04, 06, 11, 17, 18 |
| Avoidance | 11, 17, 18, 07 |
| Smaller step | 03, 04, 11, 17, 18 |
| Monitoring / diary | 06, 08, 14, 18 |
| Tiredness | 04, 08, 14, 17 |

Measured later on the index: all 7 BA concepts have >= 3 pages from >= 2 documents ([corpus_report.md](corpus_report.md)).

## Risks for the design (23 Dec → how they were handled)

| # | Risk (23 Dec) | Handled by | Status now |
|---|---|---|---|
| 1 | Files 11 and 18 contain clinician suicide-risk and medication passages | page ranges + safety lexicon + `--llm-safety` pass; flagged chunks never embedded or retrieved | 9 flagged chunks (`leeds_bam` 4, `hap_manual` 5, `va_cbtd_manual` 0 within its indexed pages); 0 retrievable |
| 2 | Case-study characters mistaken for user facts | `is_case_example`, `case_example_pages` | 92 case-example chunks, rendered as an example from the guide |
| 3 | File 11 is a faith-adapted manual (Muslim communities) | citation label | "Leeds BA-M Treatment Manual (faith-adapted BA)" |
| 4 | Worksheets (02, 03) are form-like and chunk poorly | worksheet pages stay one chunk | 64 worksheet chunks |
| 5 | Files 04, 07, 08, 14 are "all rights reserved" | `data/raw/` out of git, download script shipped | no document text, raw or derived, in the repo |

## Failed downloads (not forced, 23 Dec)

Michigan handout (403); Berkshire NHS, Exeter COVID adaptation, Masaryk x2 (HTML/cookie/login pages); NCBI COBRA manual
(reCAPTCHA; can be downloaded manually). Not added since.

## Gaps (23 Dec → now)

| Gap | Now |
|---|---|
| Crisis contacts must be a hardcoded, verified config, not retrieved from these documents | `config/crisis_contacts.yaml` (D4: India default Tele-MANAS 14416 and 112, US/UK fallback, generic "local emergency number"); replies are code templates |
| Optional additions: Michigan handout, Lejuez BATD manual | not added |
