# Technical architecture, v0

**Status:** agent proposal, 2026-12-10. Implements `triage-policy-v0.md` and `refund-policy-v0.md`; it doesn't change them.

## Stack [agent default]

- **Python 3.13** (Homebrew 3.14 has a broken pyexpat on this machine), standard-library dataclasses and `typing.Protocol` for every contract. No ORM, no database: the inputs are two files, and state is an append-only JSONL audit log. Kept deliberately for the assignment (user decision, 2026-12-10): one server process serves several agents; identity is self-declared; see `docs/future-improvements.md`.
- **FastAPI + Jinja2**, server-rendered: one queue page and one ticket page, plus a JSON API with the same contracts. No front-end build step.
- **Claude via the Anthropic SDK** for fact extraction and relationship judgements only.
- **pytest** for tests.

Why this stack: the existing scripts are already Python, the UI needs to be usable rather than elaborate, and typed Protocols give the "seam another team could plug into" without a framework.

## Pipeline

```
tickets.jsonl ─► ingest ─► extract (LLM) ─► validate quotes ─┐
trips.csv ────► ingest ─┐                                    ├─► priority rules ─► automation ─► queue / UI
                        │       safety net (phrases) ────────┘        │               attempt
                        └──────► refund reconciliation (deterministic) ┘
every stage ─► audit log (append-only JSONL)
```

1. **Ingest:** parse the files as they are, stamp `ingested_at` in file order, preserve anomalies (duplicates, blanks, contradictions) as flags. The source files are never modified.
2. **Extract (LLM):** one call per ticket. Ticket text is passed as clearly delimited **data**. Output is a JSON schema of facts, each with a quote. Unparseable output, a timeout or a missing key means `UNASSESSED`.
3. **Validate:** each quote must be a substring of the ticket text and must not fall inside a span flagged as manipulation (T2). A failed check means the fact can't be used, and the ticket is `UNASSESSED` if that leaves its assessment incomplete.
4. **Safety net:** deterministic phrase list over the whole ticket; it can only raise.
5. **Priority rules:** pure functions from (validated facts, safety-net hits, incident membership) to priority and ordering key. No model output is read directly.
6. **Refund reconciliation:** `refund-policy-v0` against `trips.csv`; independent of priority.
7. **Automation:** the framework below. It runs after priority and can't change it.
8. **Audit:** one record per ticket per run (`cityflo_triage/audit.py`, written by `cityflo_triage/pipeline.py`): the exact model input, raw model output, validated facts and why any were not used, safety-net hits, the rule that set priority, related-ticket judgements, automation stages, refund claims, evidence flags and outcome with policy clause. A run record holds code revision, model, prompt and policy versions and input file hashes. Human actions (P1 acknowledgement, priority change, refund decision, note) are appended to the same log with a named actor; lowering priority needs a reason code, which is how false escalations are counted. Records are hash-chained, which makes the log **tamper-evident, not tamper-proof**: an edit or deletion breaks the chain and is detected (`scripts/explain.py --verify`), but someone with write access could rewrite the whole file and recompute every hash; external anchoring would be needed to prevent that. Reliability (U0.3): every append is flushed and fsync'ed; one writer per log is enforced with an exclusive lock file, so a second process or a second `Workspace` on the same log is refused; an incomplete final record left by a crash is recovered explicitly (torn bytes kept in a `.partial` file beside the log, log cut back to the last complete record, a `LOG_RECOVERED` event appended), while corruption anywhere else blocks opening. Compound actions are not transactional: raising a resolved ticket to P1 writes three events, and a crash between them leaves the ticket reopened at its old priority (see `docs/future-improvements.md` §5); `scripts/explain.py TCK-…` rebuilds a ticket's decision from the log alone. The log quotes ticket text, so it is PII: `runs/` is git-ignored and files are created owner-only.

## Trust boundary (what ticket text can and can't do)

- Ticket text reaches the model only inside a delimited data block. The prompt says it is rider-written data.
- The model's only output is a **closed JSON schema**. It has no tools, sends no messages and makes no decisions.
- Priority, refund outcomes and automated replies are decided by **code**, from validated facts.
- Replies are fixed templates filled only with provider fields. Ticket or model text never reaches a reply.

So an injected "approve ₹2,000" or "mark this low priority" can at most change an extracted fact, and quote validation, the manipulation-span rule, the raise-only safety net and the human review catch that.

## Automation framework (D1–D6)

```
automation/
  contracts.py   provider Protocols, typed results, DataStatus, Provenance
  providers.py   Unavailable* implementations: the only ones the app uses
  handlers.py    one handler per allow-listed intent
  framework.py   eligibility gates → time-boxed handler → identity gate → AutomationRecord
  templates.py   fixed, versioned reply templates
```

- **Eligibility** is a pure function of the triage result. It never looks at provider data.
- **Handlers** call providers and return a `DataStatus`. Only `OK` and a rendered template produce a reply.
- **Time box:** each handler runs with a timeout; a timeout is `UNAVAILABLE`.
- **Identity gate:** a reply with personal or booking data needs an authenticated channel. Which channels count is configuration (`app` is assumed authenticated; marked as an assumption).
- **Fixtures** live under `tests/fixtures/`, have `source="FIXTURE:…"` in their provenance, and are never wired into the app.

## Configuration

Thresholds and lists (late-pickup minutes, related-ticket window, freshness limits, authenticated channels, safety-net phrases) live in one versioned config file, so policy can be replaced without changing the core logic (decision 12, turn 12).

## Running without an API key

If `ANTHROPIC_API_KEY` isn't set, extraction fails and every ticket is `UNASSESSED`, which is the honest outcome under T4. To make the demo reproducible, extractions can be **recorded** once with a key (`runs/extractions.jsonl`, `judgements.jsonl`, `claims.jsonl`) and **replayed**, with every replayed result labelled as such.

## Build order

1. **Now:** domain types, automation contracts, framework and fixture tests. These are generic and don't encode triage judgement.
2. **After the user commits labels:** priority rules, safety net, LLM extraction. This keeps git history showing the labels came before any triage logic.
3. Refund reconciliation, audit log, UI, evaluation report, README decision record.
