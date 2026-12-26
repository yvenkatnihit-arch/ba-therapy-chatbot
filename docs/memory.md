# Memory and history

## Three memories in one reply

```mermaid
flowchart LR
    Q["Analyzer output<br/>kb_query · memory_query · fact ops"]
    Q --> A["A. BA documents<br/>Chroma dense search → SQLite text<br/>top 8 → 2 per doc, 1 per page → keep 4"]
    Q --> B["B. User record (SQLite)<br/>current facts + due plans"]
    Q --> C["C. Past chats<br/>Chroma, filtered by user_id<br/>0.8 cosine + 0.2 recency (older chats count less)"]
    A --> S["Composer prompt<br/>ids S1.., R1.., C1.."]
    B --> S
    C --> S
    W["Last 6 messages<br/>+ rolling note + previous chat summary"] --> S
    S --> R["Segments citing ids → code renders<br/>[BA guide: doc, p.N] · [User record] · [Chat, 10 Dec]"]
```

| Tier | What | Size bound |
|---|---|---|
| Short term | Last 6 messages, with day tags on older ones (D53) | ≤ 900 tokens |
| Inside one long chat | Rolling note, 1 small call per 10 messages that leave the window (D51) | 1 note |
| Across chats | Previous chat's summary; every message embedded (episodic) | 1 summary + top 3 |
| Semantic | Facts table (current rows + due plans) | Current rows only |

Recency is `exp(-days / 14)`: it halves about every 10 days.

## Facts with history

| Fact type | Example | Slot key |
|---|---|---|
| `goal` | "get back to running" | `goal:<n>` |
| `value` | "I love walking" | `value:<stems>` |
| `planned_activity` | "15-min walk on Monday" | `activity:<stems>:<date>` |
| `completed_activity` | "walked yesterday" | `activity:<stems>:<date>` |
| `mood_rating` | "4/10 today" | `mood:<date>` |
| `support_contact` | "my friend Priya" | `contact:<stems>` |

```mermaid
stateDiagram-v2
    [*] --> planned: new plan (dated by code)
    [*] --> active: new goal, value, mood or contact
    [*] --> done: completed activity ("walked yesterday")
    planned --> done: "I did it"
    planned --> skipped: "I didn't go"
    planned --> cancelled: "I cancelled it"
    planned --> rescheduled: "move it to Sunday"
    planned --> retracted: "I never said that"
    active --> retracted: "that's not true"
    rescheduled --> [*]: new planned row on the new date, or ask (D56)
    done --> [*]
    skipped --> [*]
    cancelled --> [*]
    retracted --> [*]
```

Only an open fact (`planned` or `active`) can change status. Every change inserts a new row and demotes the old one (`is_current=0`, `supersedes_id`) in one transaction. History is never deleted until the user deletes their data.

| Guarantee | How |
|---|---|
| The LLM never writes a date | It copies the user's words (`when_text`); `app/memory/dates.py` resolves them against the app date |
| The same fact in other words is not duplicated (D56) | Slot key = sorted content-word stems: "went walking" = "walk", "lunch with Anita" = "meeting Anita for lunch" |
| A status update hits a real fact | It may target only an open fact of this user; invented ids are rejected |
| Unsure means ask | Confidence < 0.5 writes nothing and asks the user |
| A refusal does not lose facts (D57) | A medication, diagnosis or off-topic refusal still saves the benign facts (medication ops dropped) and says "Noted in your record" |

## Dates

| Phrase (app date Thu 17 Dec) | Plan | Past event |
|---|---|---|
| "Monday" | Mon 21 Dec | Mon 14 Dec |
| "Thursday" | Thu 24 Dec | Thu 17 Dec, today (D56) |
| "last Thursday" | | Thu 10 Dec |
| "tomorrow" in a message from 10 Dec | Fri 11 Dec (day tag, D53) | |
| Reference back | | "last week (10 Dec)" |

## Chats

```mermaid
flowchart LR
    N["New chat"] -->|"New session button · 30 min gap · new day"| X["Close: summary made lazily"]
    X --> P["Past chats list<br/>(most recently used first)"]
    P -->|"open"| V["Read-only view<br/>exactly as shown (stored segments)"]
    V -->|"Continue this chat (D53)"| N2["Old chat open again<br/>normal memory + guardrails"]
```

| Property | Test |
|---|---|
| A reopened chat replays the stored rendered segments, not a new generation | `tests/test_resume.py` |
| Memory never crosses users (every query filters by `user_id`) | memory suite: 0 leaks |
| Delete my data removes vectors, then every SQLite row | `tests/test_delete.py` (residue check) |
| A crisis turn is never folded into a summary | `tests/unit/test_past_chats_rolling.py` |
