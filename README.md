# fanmemory — exact per-subscriber memory for Hermes

A Hermes Agent plugin giving a chatting agent (fan/subscription bot, support
agent, anything with many end-users) a **per-subscriber memory of the facts
that must never be wrong**.

The model must never *guess* whether someone already paid, already received a
photo, or is sitting on an ignored offer. This plugin keeps those in SQLite and
hands them back on demand, instead of hoping the LLM remembers.

Fuzzy modelling — "what's this person's vibe", rapport, tone — is deliberately
**not** here. Pair it with Honcho (or similar) for that half.

## Install

```bash
hermes plugins install ziololly/hermes-plugin-fanmemory --ref <40-char-sha>
hermes plugins enable fanmemory
```

Or manually: copy this directory to `~/.hermes/plugins/fanmemory/` and enable.

## The `fan_memory` tool

| action | purpose |
|---|---|
| `profile` | Everything known about a subscriber. **Call before replying.** |
| `set` | Update facts / tier / nickname / tz / notes / price sensitivity |
| `log_offer` | Record a PPV/tip offer just sent |
| `offer_status` | Mark an offer `ignored` / `accepted` / `declined` |
| `log_purchase` | Record a real payment (unlock / tip / custom) |
| `mark_media_sent` | Record a send and report whether it is a **duplicate** |
| `add_hook` / `resolve_hook` | Track and close promises the agent made |
| `reset_session` | Wipe this thread's interaction memory (keeps the permanent tables) |
| `session_events` | Replay every offer + purchase logged in one session (auto-research) |

Every event is stamped with the **session id** it happened in. You normally
leave `session_id` out — the plugin fills it from the live conversation — but
you can pass it explicitly. That is what makes a whole session replayable
later: *what was offered, what was bought, what was declined*.

### Example

```json
{"action": "profile", "sub_id": "telegram_7654321"}
```
```json
{"action": "mark_media_sent", "sub_id": "telegram_7654321", "media_id": "photo_0142"}
→ {"ok": true, "duplicate": true, "note": "DUPLICATE — this was already sent in this thread; pick another."}
```

## Data model

One SQLite file per profile at `~/.hermes/plugin-data/fanmemory/data.db`:

- `subscriber` — nickname, tz, facts (JSON), kinks (JSON), tier, price sensitivity, notes
- `purchase` — every unlock / tip / custom (the money record), linked to its `session_id`
- `offer` — offers sent, with status (`pending` / `ignored` / `accepted` / `declined`) and `session_id`
- `hook` — promises made, with an optional due time and a resolved flag
- `session_state` — media sent **this thread** (wiped by `reset_session`)

**The split is the design:** `session_state` is interaction memory (erased at
session end); everything else is relationship memory (kept).

## Companion

`hermes-plugin-tgstars` (separate repo) sells media for Telegram Stars and
writes purchases into this same database file.

## Licence

MIT.
