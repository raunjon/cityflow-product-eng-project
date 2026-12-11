# UI implementation plan

**Status:** approved by the user on 2026-12-10, with the changes in their second review folded in. The user's words are recorded in `decisions.jsonl`.
**Sources:** `docs/triage-policy-v0.md`, `docs/refund-policy-v0.md`, `docs/architecture.md`, `decisions.jsonl`, and the backend in `cityflo_triage/` as of commit `9b0fc99`.
**Constraints:** no new product scope, no settled decision reopened, and the evaluation labels are never read or displayed.

## 1. Engineering workflow

This is the user's usual workflow, minus Jira.

| Step | Rule |
|---|---|
| Tracking | This file replaces Jira. One task = one feature branch = one PR. Status is in §7. |
| Integration branch | `master`. |
| Branch | `ui/<task>-<slug>`, e.g. `ui/u0.1-state-log`. |
| Stacking | A task whose parent hasn't merged yet branches from the parent's branch, and its PR targets that branch. Tasks that don't depend on each other are built in parallel. |
| After a parent merges | The dependent PR is retargeted (`gh pr edit --base`) to the parent's own base, and its diff is checked so it contains only its own task. |
| Merge method | **Merge commit, not squash.** Squashing a parent rewrites its commits, which would leave a stacked child's diff dirty and need a force-push to fix. Merge commits keep the stack clean without one. |
| PR content | `.github/pull_request_template.md`: objective, changes, design decisions and trade-offs, dependencies, acceptance criteria checklist, test results, screenshots, limitations and risks, security and privacy. |
| Review request | As soon as a PR is opened, I post an `@codex review` comment. If posting fails, or no Codex response shows the integration is active, I report that and don't claim a review has started. |
| After the request | I **stop**. The user assesses Codex's findings. I change only what the user accepts, in new commits on the same branch. I resolve no findings on my own. |
| History | No force-pushes, no rebases of pushed branches, no amended commits. The review and fix history stays as it happened. |
| Merge | Only with the user's explicit approval, every time. |
| How it's run | Step by step in the project skill `.claude/skills/running-a-ui-task` (start, build, PR, review rounds, merge, ledger on `master`). |

## 2. Proposed UI (approved)

### 2.1 Design stance

- **Agent workflow first:** server-rendered FastAPI and Jinja2 pages, plain CSS, and a few lines of vanilla JavaScript for alert polling. There's no JavaScript framework and no build step.
- **Visual style:** calm and dense, with one accent colour reserved for P1. Priority is always shown as text as well as colour.
- **Rider text is data:** quoted text always appears in a distinct "rider said" style, never styled like system output (triage principle 4).
- **Pull, not browse:** the primary action is **Next ticket**, which assigns the top unclaimed ticket in queue order. The full queue is visible for awareness.
- **Claims, not verdicts:** every model fact is shown with its quote, and every deterministic decision names its rule or policy clause.

### 2.2 Screens

**1. Queue**
- **Alert band:**
  - unacknowledged P1s with their age;
  - one consolidated UNASSESSED alert (T4);
  - the capacity alert (§3.3).
- **Groups:** P1, UNASSESSED, P2 (journey enquiries first, T7), then P3.
- **Each row:** ID, channel, age, intent, the reason for its priority, claimed by, automation, refund badge and incident marker.
- **Controls:** **Next ticket**, and a filter to show automated tickets.

**2. Ticket.** Panels in a fixed order, so safety always comes before money (refund policy G1):
1. Header: priority, the rule that set it, claim state and acknowledgement.
2. Rider message, with manipulation spans marked "instructions aimed at the system — ignored".
3. Assessment: intent and facts with their quotes; facts not used, with the reason; safety-net hits; disagreements; whether the assessment was replayed or live.
4. Related tickets and incident.
5. Automation (§3.4).
6. Refund: outcomes, evidence, flags, booking history and the decision form.
7. Trip context, marked "context only" on P1s.
8. Actions and audit timeline.

**3. Lead view**
- escalated P1s;
- downgrades and the false-escalation metric;
- audit-log integrity;
- run provenance.

**Identity:** agent identity is **self-declared and unauthenticated**. The agent types a name, stored in a cookie, which becomes the audit `actor`; anyone can enter any name. A lead toggle opens the lead view. This is a **documented prototype limitation**, kept by the user's architecture decision (§3.6). Authentication and roles are briefed in `docs/future-improvements.md`.

## 3. Backend additions and refinements

### 3.1 Human actions that persist (U0.1)
- Every run writes a new assessment log. Human actions go to a separate **persistent, hash-chained actions log**.
- A projection combines the latest assessment with the human actions into each ticket's current state.
- Every action stores the run ID and ticket fingerprint it was made against.
- **Integrity:** the logs are **tamper-evident, not tamper-proof**. Editing or deleting a record breaks the hash chain, and the break is detected and shown. But anyone with write access can rewrite the whole file and recompute every hash. Stronger guarantees need external anchoring (for example, periodically publishing the latest hash, or write-once storage), which is out of scope.

### 3.2 Claims and alert lifecycle (U0.2)
- **Events:** `TICKET_CLAIMED`, `TICKET_RELEASED`, `TICKET_RESOLVED`, `P1_ALERT_RAISED`, `P1_REALERTED` and `P1_ESCALATED`.
- **Clock:** injectable, so tests are deterministic.
- **Persisted alert times:** `P1_ALERT_RAISED` is written once per ticket, the first time it's seen as P1, and stored in the persistent log. The 2-minute re-alert and 5-minute escalation are measured from that stored time, so **restarting the app doesn't reset escalation timers**. If a ticket is reassessed, the earliest alert time still stands.
- Re-alerts and escalations are each logged once, when first detected.
- **Reopening** (PR #2 review, user decision): raising a resolved ticket to P1 reopens it (`TICKET_REOPENED`) and starts a **fresh** alert cycle, with a new acknowledgement needed. Within an open case the earliest alert time still stands. Any other priority change on a resolved ticket is refused.

### 3.3 False-escalation metric: human-confirmed outcomes only
The metric uses only outcomes confirmed by a human. Model output and evaluation labels are never inputs.

- **False escalation** is either:
  - a P1 a human lowered with reason code `no_safety_issue` or `misread`; or
  - a P1 resolved with the safety outcome `false_escalation`.
- **Confirmed P1:** a P1 resolved with the safety outcome `safety_confirmed`. Resolving a P1 therefore requires one of those two safety outcomes. Acknowledging a P1 confirms nothing.
- **Not counted:** P1s downgraded as `duplicate`, `resolved_elsewhere` or `other`. They say nothing about whether the safety call was right.
- **Ratio and alert:** the ratio is false escalations to confirmed P1s, per calendar day in IST (policy §8: "reported daily"). Above 10:1, the lead view shows a capacity alert. Nothing is ever loosened automatically.
- **Unavailable:** the metric shows **"unavailable — insufficient human-confirmed outcomes"** when the day has fewer than `MIN_ADJUDICATED_P1` confirmed-or-false outcomes, or no confirmed P1 at all (the ratio is undefined).
  - `MIN_ADJUDICATED_P1` defaults to 10 and lives in config.
  - The value is **confirmed by the user for the prototype** as a provisional minimum-sample threshold, not a statistically validated requirement. The 10:1 capacity-alert threshold is also kept. Neither threshold ever loosens safety rules automatically.

### 3.4 Recorded versus delivered replies
- The prototype has no outbound channel, so an automatic reply is **recorded, never delivered**.
- The projection carries a separate `delivery` state. In the prototype it is always `NOT_DELIVERED — no outbound channel`. A `REPLY_DELIVERED` event is reserved for a real channel.
- The UI shows the two separately: "Reply recorded (template id@version)" and "Delivery: not delivered — no outbound channel". It never says "sent".
- A ticket whose reply was recorded but not delivered stays visible in the automated filter. In the prototype it is not counted as resolved for the rider.

### 3.5 Unchanged
- The UI runs from saved model outputs by default, or with no model when there are none. Live model calls stay a command-line action.
- "Deny" exists only as a human decision; the system never recommends a rejection.
- Every refund decision needs a reason. An amount above the fare is allowed with a warning.

### 3.6 Architecture decision: files, one server process, several agents

The user decided this on 2026-12-10; the reasoning is in `decisions.jsonl`.

- **Storage stays file-based:** hash-chained JSONL, with **no authentication and no SQLite**. The goal is to demonstrate a multi-agent support workflow, not to build production infrastructure.
- **Several agents use the app at once through one server process:**
  - claims are atomic, so a ticket can't end up with two owners;
  - every agent sees the current queue and who owns each ticket;
  - every action is attributed to the name the agent entered.
- **Reliability safeguards (U0.3):**
  - writes are forced to disk;
  - an incomplete final record is recovered explicitly and audited, keeping the torn bytes;
  - only one writer per event log, whether another process or another `Workspace` on the same log.
- **Accepted limitations:**
  - identity is self-declared;
  - one server process;
  - compound actions are not transactional (§4 U0.3);
  - every read re-parses the whole log.
- **Future proposals:** `docs/future-improvements.md`. They are not in scope.

## 4. Tasks

Every task leaves `pytest` green and the app runnable.

### U0.1 Persistent agent state and tamper-evident actions log (backend)
- **Scope:**
  - `cityflo_triage/workspace.py`: the persistent actions log (reusing `audit.py`'s chain);
  - `project(run, actions)`, which produces each ticket's priority after overrides, notes, refund decisions, delivery state and timeline.
- **Dependencies:** none.
- **Acceptance criteria:**
  - Human actions survive a rerun and restart.
  - An override changes the projected priority but never rewrites an assessment record.
  - Each action stores the run ID and fingerprint it was made against.
  - An edited or deleted actions record is detected.
  - Delivery is reported separately from the recorded reply.
- **Testing:** unit tests on synthetic tickets for restart persistence, override projection, tamper detection and delivery state.

### U0.2 Claims, alert lifecycle and injectable clock (backend)
- **Scope:**
  - the claim, release and resolve events, with resolve requiring a safety outcome for a P1;
  - the alert events persisted;
  - the clock interface;
  - the alert-state and false-escalation projections, with `MIN_ADJUDICATED_P1` in config.
- **Dependencies:** U0.1 (the persistent log), so it is **stacked**.
- **Acceptance criteria:**
  - One active claim per ticket.
  - With a fake clock, a P1 is re-alerted at 2:00 and escalated at 5:00, each logged once.
  - Restarting doesn't reset timers.
  - The metric follows §3.3 exactly, including "unavailable".
- **Testing:**
  - fake-clock boundary tests at 1:59, 2:00, 4:59 and 5:00;
  - a restart test for timers;
  - double-claim tests;
  - metric tests covering the minimum-sample boundary, zero confirmed P1s, the excluded reason codes and ratios above and below 10:1.

### U0.3 Event-log reliability (backend)
- **Scope:** `cityflo_triage/audit.py` and `cityflo_triage/workspace.py`.
  - **Durable writes:** every append is flushed and `fsync`ed.
  - **Torn final record:** detected when the log is opened.
    - If the last line is a complete, hash-valid record missing only its newline, the newline is restored.
    - Otherwise the torn bytes are copied to a recovery file next to the log. The log is cut back to the last complete record, and a `LOG_RECOVERED` event records the offset, length, hash of the torn bytes and the recovery file.
    - Nothing is discarded without a record.
    - A corrupt record anywhere other than the end is **not** auto-repaired: the log refuses to open.
  - **Exclusive writer:** opening a log takes an exclusive lock on a lock file. A second process, or a second `Workspace` or `AuditLog` on the same log, is refused with a clear error. `close()` and context-manager support release the lock.
  - **Integrity checking:** `verify_chain` reports an incomplete final record instead of crashing.
  - **Documentation:** the remaining multi-event atomicity limitation is written up in `workspace.py`, `docs/architecture.md` and here.
- **Dependencies:** none (U0.2 is merged).
- **Acceptance criteria:**
  - Each append is forced to disk.
  - A truncated final record is recovered with its bytes preserved and the recovery audited.
  - The chain verifies after recovery.
  - A complete record missing its newline is kept, not discarded.
  - A corrupt middle record blocks opening.
  - A second writer in the same process or another process is refused.
  - The atomicity limitation is documented.
- **Multi-event limitation (documented, not fixed):** raising a resolved ticket to P1 writes `TICKET_REOPENED`, then `PRIORITY_CHANGED`, then the alert. A crash in between leaves the ticket reopened at its old priority. That state is consistent, but it isn't the action the agent asked for. Transactional grouping is future work.
- **Testing:** regression tests for the forced write (with `os.fsync` patched), torn-line recovery, newline repair, a corrupt middle record, verification of a torn file, a second writer in the same process, and a second writer in a subprocess.

### U1 App shell, identity and queue
- **Scope:**
  - `cityflo_triage/web/`: the app factory, base layout, name cookie and queue page;
  - `POST /next`;
  - **lead view shell and ticket page shell, with named slots** that later tasks fill;
  - `scripts/serve.py` and `.claude/launch.json`.
- **Dependencies:** U0.3 (merged; it relies on the single-writer `Workspace` lifecycle). Branch from `master`.
- **Acceptance criteria:**
  - The queue order matches `queue_key`, with UNASSESSED next to P1.
  - Next never assigns a claimed ticket and never skips a P1.
  - Automated tickets can be filtered in.
  - Actions are refused without a name. The UI states that identity is self-declared and unauthenticated.
  - **Multi-agent:** several agents can use the app at once.
    - Concurrent Next and claim requests never give a ticket two owners.
    - The queue shows each ticket's current owner and refreshes on its own every 15 s.
    - Every action is attributed to the agent who made it.
  - The app starts without an API key.
  - **Log-format compatibility:** a committed actions log written by today's code (synthetic data; every human action kind, the alert lifecycle, a reopen, a delivered reply and a recovered torn record) still verifies, projects to the committed expected state and accepts appends. A deliberate format change adds a new versioned fixture; it never rewrites the old one. Added at the user's request, in place of HTML snapshot tests, which would churn with every UI task.
- **Testing:** FastAPI `TestClient` tests; the log-format fixture test; a **multi-agent integration test** in which several clients, each with a different agent name, race Next and claim against one server instance. It checks for no duplicate ownership, that each client sees the others' claims, and that the audit actors are correct. Also a check in the in-app browser, with a screenshot.

### U2 Ticket detail: message, assessment, automation and trip context
- **Scope:** ticket panels 1, 2, 3, 5 and 7, each its own partial and route module.
- **Dependencies:** U1 (merged). Branch from `master`.
- **Acceptance criteria:**
  - Every fact shows its quote, and facts not used show the reason.
  - Manipulation spans are marked.
  - Automation shows eligibility, gate, data status, provenance and fallback reason, with recorded and delivered shown separately (§3.4).
  - Invalidated trip fields are marked, and "context only" appears on P1s.
  - Ticket text is escaped: a `<script>` test renders as text.
- **Testing:** rendering tests for each panel state; an escaping test; a browser check.

### U3 P1 alerts, acknowledgement and escalation
- **Scope:**
  - the alert band, polled every 15 s from a JSON endpoint;
  - the Acknowledge action;
  - re-alerts and escalations in the band and the lead view's escalation slot;
  - the consolidated UNASSESSED alert.
- **Dependencies:** U2 (merged). Branch from `master`.
- **Acceptance criteria:**
  - A new P1 appears without a reload.
  - Acknowledging records the actor and time.
  - Timers follow the persisted alert time.
  - UNASSESSED tickets produce one consolidated alert.
  - If polling fails, the band shows "alerts unavailable", never an empty band.
- **Testing:** endpoint tests with a fake clock; a test of polling failure; a browser check.

### U4 Related tickets and incident history
- **Scope:** ticket panel 4.
- **Dependencies:** U2 (merged). Branch from `master`.
- **Acceptance criteria:**
  - Incident members show their own priority and the incident priority.
  - Uncertain links appear on both tickets and look distinct from same-incident links.
  - "References earlier contact: none found" is shown where it applies.
- **Testing:** rendering tests with a fixed judge; a browser check.

### U5 Refund reconciliation and decision controls
- **Scope:** ticket panel 6 and the decision form.
- **Dependencies:** U2 (merged). Branch from `master`.
- **Acceptance criteria:**
  - The safety tier renders above the refund panel.
  - No system rejection recommendation appears.
  - CRITERIA_NOT_MET and RECORDS_CONTRADICT_CLAIM read as "no recommendation — evidence shown".
  - The booking history shows superseded and linked entries.
  - A decision without a reason is refused; an amount above the fare is warned about.
  - Decisions appear in the timeline.
- **Testing:** rendering tests for all seven outcomes; form validation tests; a browser check.

### U6 Overrides, resolution and audit history
- **Scope:**
  - ticket panel 8: change priority, add a note, release, and resolve (with the P1 safety outcome), plus the timeline;
  - the lead view's metric and integrity slots.
- **Dependencies:** U2 (merged). Branch from `master`. It no longer depends on U3 or U5:
  - the lead view shell now comes from U1;
  - the timeline is generic over audit events, so it shows refund decisions without needing U5's code.
- **Acceptance criteria:**
  - Lowering priority needs a reason code; raising doesn't.
  - Overrides move the ticket in the queue but keep the original assessment visible.
  - Resolving a P1 requires a safety outcome.
  - The metric follows §3.3, including "unavailable".
  - A tampered log shows "integrity check failed — log altered".
  - The timeline lists system and human events in order, with actors.
- **Testing:** form and projection tests; a tamper test; an end-to-end walkthrough recorded in the PR: Next, acknowledge, downgrade, decide a refund, resolve.

## 5. Dependency graph and branches

```
master
 ├─ ui/u0.1-state-log            merged (#1)
 ├─ ui/u0.2-claims-alerts        merged (#2)
 ├─ ui/u0.3-reliability          merged (#3)
 ├─ ui/u1-queue                  merged (#4)
 ├─ ui/u2-ticket                 merged (#5)
 ├─ ui/u3-p1-alerts              merged (#6)
 ├─ ui/u4-related                merged (#7)
 ├─ ui/u5-refunds                merged (#8)
 └─ ui/u6-overrides-audit        merged (#9)
```

- **Critical path:** none: U0.1 to U6 are merged. The UI is complete.
- **Conflicts:** each of the last four owns its own route module, partial template and tests. They meet only at the slot names that U1 and U2 define, so the four PRs shouldn't conflict.
- **Retargeting:** when a PR merges into `master`, its direct children are retargeted to `master`. I then check each child's diff (`gh pr diff`, and the file list against the task's scope) and report the result on the PR.
- **Integration check:** after the last UI PR merges, run the full `pytest` suite and the end-to-end walkthrough on `master`.

## 6. Out of scope (unchanged)

- Authentication, roles, a database, multiple processes, transactional compound actions and snapshots: all briefed in `docs/future-improvements.md`.
- Outbound messaging.
- Live providers.
- Approved-answer content.
- Cross-rider correlation.
- Queue ageing.
- A "rerun live" button.
- Showing evaluation labels.

The README and the evaluation are separate tasks, outside this workflow.

## 7. Task status

| Task | Branch | Base | Status | PR |
|---|---|---|---|---|
| U0.1 | `ui/u0.1-state-log` | `master` | merged (104ef38) | [#1](https://github.com/raunjon/cityflow-product-eng-project/pull/1) |
| U0.2 | `ui/u0.2-claims-alerts` | `master` | merged (a5f858c) | [#2](https://github.com/raunjon/cityflow-product-eng-project/pull/2) |
| U0.3 | `ui/u0.3-reliability` | `master` | merged (c735be0) | [#3](https://github.com/raunjon/cityflow-product-eng-project/pull/3) |
| U1 | `ui/u1-queue` | `master` | merged (7e884ca) | [#4](https://github.com/raunjon/cityflow-product-eng-project/pull/4) |
| U2 | `ui/u2-ticket` | `master` | merged (96b76df) | [#5](https://github.com/raunjon/cityflow-product-eng-project/pull/5) |
| U3 | `ui/u3-p1-alerts` | `master` | merged (2725e48) | [#6](https://github.com/raunjon/cityflow-product-eng-project/pull/6) |
| U4 | `ui/u4-related` | `master` | merged (c7d022c) | [#7](https://github.com/raunjon/cityflow-product-eng-project/pull/7) |
| U5 | `ui/u5-refunds` | `master` | merged (645c6ad) | [#8](https://github.com/raunjon/cityflow-product-eng-project/pull/8) |
| U6 | `ui/u6-overrides-audit` | `master` | merged (34c4092) | [#9](https://github.com/raunjon/cityflow-product-eng-project/pull/9) |
