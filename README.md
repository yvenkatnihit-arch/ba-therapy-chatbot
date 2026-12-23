# BA Therapy-Support Chatbot

A chat assistant that supports people with low mood using **Behavioral Activation (BA)**. Each reply combines three sources: BA documents (cited by document and page), the user's stored facts, and earlier chats. It runs inside strict safety guardrails.

> **Not a therapist.** This is a coaching demo built for a take-home assignment and uses synthetic data only. If you are in crisis in India, call **Tele-MANAS 14416** or emergency **112**.

**Status: work in progress.** Setup instructions, the architecture note, guardrail test results and screenshots will be added as the project is built.

- Plan: [docs/PLAN.md](docs/PLAN.md)
- Decisions: [docs/DECISIONS.md](docs/DECISIONS.md)
- Progress log: [docs/WORKLOG.md](docs/WORKLOG.md)
- Corpus audit: [docs/data_inspection.md](docs/data_inspection.md)

## Source documents
The BA PDFs are not stored in this repository. Several are "all rights reserved", so a script downloads them from their public sources instead:

```bash
bash scripts/download_raw.sh
```
