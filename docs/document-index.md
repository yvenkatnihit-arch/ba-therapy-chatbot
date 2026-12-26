# Document index and versioning

## The 16 BA documents

| Document (as cited) | Publisher | Audience | Pages in file | Pages indexed | Chunks |
|---|---|---|---|---|---|
| [CCI Behavioural Activation Worksheet (Fun and Achievement)](https://www.cci.health.wa.gov.au/~/media/CCI/Mental%20Health%20Professionals/Depression/Depression%20Worksheets/Depression%20Worksheet%20-%2002%20-%20Behavioural%20Activation.pdf) | Centre for Clinical Interventions, Western Australia | self-help | 1 | 1 | 1 |
| [UBC Allard Behavioral Activation Tips and Worksheet](https://allard.ubc.ca/sites/default/files/2021-10/Behavioral%20Activation%20tips%20and%20worksheet.pdf) | UBC Allard | self-help | 7 | 7 | 10 |
| [Get Active, Feel Good! (Warwick, BAcPAc)](https://warwick.ac.uk/services/dc/training/pgr/phd_wellbeing/ba_control.pdf) | University of Warwick (BAcPAc) | self-help | 28 | 22 | 26 |
| [ELFT NHS Behavioural Activation Guide](https://www.elft.nhs.uk/sites/default/files/2022-05/behavioural-activation.pdf) | East London NHS Foundation Trust | self-help | 14 | 10 | 15 |
| [Flinders University Move Yourself Out of Depression workbook](https://www.flinders.edu.au/content/dam/documents/engage/community/cbt/2-behavioural-activation.pdf) | Flinders University | self-help | 45 | 24 | 24 |
| [BAcPAc case study: Jane](https://cedar.exeter.ac.uk/v8media/facultysites/hls/cedar/resources/BAcPAc_Jane_Final_2.pdf) | University of Exeter (CEDAR) | self-help | 28 | 22 | 24 |
| [Leeds BA-M Treatment Manual (faith-adapted BA)](https://medicinehealth.leeds.ac.uk/download/downloads/id/290/ba-m-manual-february-2016.pdf) | University of Leeds | clinician | 85 | 39 | 86 |
| [VA Living with Purpose: Clinician Guide](https://www.mirecc.va.gov/VISN16/docs/Living_With_Purpose_Provider_Brochure.pdf) | US VA (MIRECC) | clinician | 9 | 4 | 4 |
| [VA MyBriefCBT Provider Manual: Engaging in Activities to Improve Mood](https://mirecc.va.gov/MIRECC/visn16/docs/mybriefcbt-provider-manual.pdf) | US VA (MIRECC) | clinician | 110 | 9 | 10 |
| [BAcPAc case study: Mark](https://www.cisss-lanaudiere.gouv.qc.ca/fileadmin/internet/cisss_lanaudiere/Professionnels/PQPTM/Get_active_Mark.pdf) | CISSS de Lanaudière | self-help | 28 | 21 | 23 |
| [VA Living with Purpose: workbook](https://www.mirecc.va.gov/VISN16/docs/Living_With_Purpose.pdf) | US VA (MIRECC) | self-help | 55 | 47 | 54 |
| [VA CBT for Depression Therapist Manual](https://www.mirecc.va.gov/docs/CBT-D_Manual_Depression.pdf) | US VA (MIRECC) | clinician | 227 | 23 | 47 |
| [VA CBT Strategies Guide](https://mirecc.va.gov/mirecc/visn16/docs/cbt-strategies-guide.pdf) | US VA (MIRECC) | mixed | 103 | 13 | 13 |
| [Healthy Activity Program (HAP) Counsellor Manual](https://comdis-hsd.leeds.ac.uk/wp-content/uploads/sites/50/2019/09/Swazi-HAP-training-manual-10122018.pdf) | HAP, Eswatini adaptation (Leeds-hosted) | counsellor | 68 | 28 | 55 |
| [CCI Back from the Bluez, Module 2: Behavioural Strategies](https://www.cci.health.wa.gov.au/~/media/CCI/Consumer%20Modules/Back%20from%20The%20Bluez/Back%20from%20the%20Bluez%20-%2002%20-%20Behavioural%20Strategies.pdf) | Centre for Clinical Interventions, Western Australia | self-help | 11 | 9 | 20 |
| [ABCT Behavioral Activation Fact Sheet](https://www.abct.org/wp-content/uploads/2024/04/BehavioralActivation.pdf) | ABCT | self-help | 2 | 2 | 7 |
| **Total: 16 documents** | | | **821** | **281** | **419** |

`scripts/download_raw.sh` downloads them. Several are "all rights reserved", so no document text, raw or derived, is stored in this repository. Left out of the index: covers, contents, references, assessment chapters and blank forms. The exact page ranges are in `config/manifest.yaml`.

## Chunking rules

| Rule | Value |
|---|---|
| Unit | One PDF page. A chunk never crosses a page, so it always has one page to cite |
| Size | About 400 tokens with 50 overlap |
| Split order | Paragraph, line, sentence, `;`, `,`, space |
| Worksheets | A form-like page stays one chunk (64 chunks) |
| Example stories | 92 chunks about fictional people, shown as "an example from the guide, not you" |
| Embedded text | Document name, page and section heading, then the chunk text |
| Page number cited | The 1-based PDF page, which can differ from the printed number |
| Citation link | In the chat app, a guide citation opens the PDF at the cited page (`app/web/guides.py`) |

**Safety filter.** Clinician passages on suicide risk or dosage are stored but never searched. With `--llm-safety`, 9 chunks are held back and 410 are searchable. The Docker first run uses only the keyword filter, which is stricter: 17 held back, 402 searchable.

## Building the BA index (incremental, D49)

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

## What is versioned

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
    E["Edit a prompt"] --> B["Bump version"] --> T["Measure on the frozen set"] --> H["history.csv row<br/>+ report folder"] --> DEC["decision log entry"]
```

Frozen sets measure, they never tune. Tuning uses separate sets (`journey_dev.yaml`, `facts_dev.yaml`, the output dev split).
