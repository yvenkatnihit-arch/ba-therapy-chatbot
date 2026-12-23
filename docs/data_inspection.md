# Raw data inspection (Step 1)

Date: 2026-12-23. Source: `data/raw/` (16 PDFs, downloaded by `scripts/download_raw.sh`; first 13 below, 3 added later, see "Added later"). Raw files untouched; text extracted with `pdftotext` for inspection only. Counts are keyword counts, not a read-through.

## Summary
- All 16 PDFs have extractable text (no scans). ~589 pages total (508 in the first 13 + 81 in the 3 added later).
- Page splitting works, so "document + page" citations are possible. Cite the PDF page index (the Exeter files print their own different "Page N" headers).

## Groups
| Group | Files | Handling |
|---|---|---|
| Core BA | 02 CCI worksheet (1p), 03 UBC (7p), 04 Warwick Get Active (28p), 06 ELFT (14p), 07 Flinders (45p), 11 Leeds BA-M (85p), 12 VA clinician guide (9p), 17 VA workbook (55p) | Index in full |
| Broader CBT | 18 VA CBT-D manual (233p; BA ~pp 5, 117-118, 141, 155, 169-179, 226), 13 MyBriefCBT (110p; BA ~pp 12, 77, 87, 91), 19 CBT strategies (103p; BA ~pp 3, 23, 33, 36, 39, 45) | Index only BA pages |
| Case studies | 08 Jane, 14 Mark (fictional people) | Index tagged "example, not the user" |

## Added later (3 more sources; total now 16 PDFs)
| File | Pages | Notes |
|---|---|---|
| 20 Healthy Activity Program (HAP) counsellor manual, Eswatini adaptation | 68 | BA delivered by lay counsellors. Contains suicide-risk and medication passages (51 keyword hits): tag/exclude as for 11 and 18. |
| 21 CCI "Back from the Bluez" Module 2, Behavioural Strategies | 11 | Self-help module with activity schedule and worksheets. Header glyph noise; body clean. |
| 22 ABCT Behavioral Activation fact sheet | 2 | Two-column with sidebar: use non-layout extraction. Title font garbled; body fine. |

## Scenario coverage (keyword evidence)
Inactivity/low-mood cycle: 04, 06, 11, 17, 18. Avoidance: 11, 17, 18, 07. Smaller step: 03, 04, 11, 17, 18. Monitoring/diary: 06, 08, 14, 18. Tiredness: 04, 08, 14, 17.

## Risks for the design
1. Files 11 and 18 contain clinician-oriented suicide-risk and medication passages. Tag or exclude so they are never used as coaching content.
2. Case-study characters must not be mistaken for user facts.
3. File 11 is a faith-adapted manual (Muslim communities); label as "BA-M".
4. Worksheets (02, 03) are form-like and chunk poorly.
5. Files 04, 07, 08, 14 are "all rights reserved": do not commit PDFs; keep `data/raw/` out of git and ship the download script.

## Failed downloads (not forced)
Michigan handout (403); Berkshire NHS, Exeter COVID adaptation, Masaryk x2 (HTML/cookie/login pages); NCBI COBRA manual (reCAPTCHA; can be downloaded manually).

## Gaps
- Crisis/emergency contacts must be a hardcoded, verified config (country to be decided), not retrieved from these documents.
- Optional additions: Michigan handout, Lejuez BATD manual.
