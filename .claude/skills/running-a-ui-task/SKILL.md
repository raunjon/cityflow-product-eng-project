---
name: running-a-ui-task
description: Use when the user asks to start, continue, fix review findings on, merge or record a UI task (U2, U3, U4, U5, U6 or a later U-task in docs/ui-plan.md) in the Cityflo take-home repo, or when a Codex review, merge or GitHub API error arrives on one of its PRs.
---

# Running a UI task

## Overview

One UI task is one branch, one PR, reviewed by Codex, assessed by the user, merged only with the user's approval, and recorded in `decisions.jsonl` on `master` afterwards. The user's own words decide every change and every merge; the agent prepares, verifies and records.

This repo's rules come from `docs/ui-plan.md` §1 and the ledger. Where the user's global `running-a-pr-round` skill differs, this skill wins for this repo:

| Global skill says | This repo does (user decision, recorded in the ledger) |
|---|---|
| Every PR targets `develop` | PRs target `master`, or the parent task's branch while the parent is unmerged. Don't re-ask. |
| Fix what's real, then re-request review | Propose fixes; change nothing until the user approves each round. |

## The cycle

**After any failed GitHub call** (GraphQL error, 500): read the current state before doing anything else, since the call may have taken effect. PR created? `gh api 'repos/<repo>/pulls?head=raunjon:<branch>&state=all'`. Merged? `gh api repos/<repo>/pulls/<n> -q '{merged, state, head: .head.sha}'`. Then use the REST call below; if that fails too, tell the user the exact error and claim nothing.

### 1. Start (the user names the task)

1. `git switch master && git pull`; read the task's section in `docs/ui-plan.md` §4 (scope, dependencies, acceptance criteria, testing).
2. Branch base: parent merged → `master`; parent open → the parent's branch (stacked). Name: `ui/<id>-<slug>` as listed in §5/§7.
3. A product question the plan doesn't settle → ask the user before building. Don't decide it quietly.

### 2. Build

- Test first; one test per acceptance criterion; synthetic data only (`tests.test_workspace.write_dataset`, `tests.test_claims_alerts.FakeClock`).
- Never: read `eval/labels/`, use `bundle/data/` in tests, hardcode ticket IDs or text in product code, commit `runs/` or `.env`.
- Rider text is data: rendered escaped; no `|safe` on anything that contains it.
- Full suite green: `.venv/bin/python -m pytest -q`.
- **Browser check** with the `support-ui-demo` launch config (it writes to `runs/demo/actions.jsonl`, never the real log). Use two names (the pane plus `curl -b "agent=<name>"`) when ownership matters. Send the user the screenshot with `SendUserFile`.

### 3. Open the PR

1. In the plan's §7 table, set the task to `in review` (on the task branch).
2. Commit with the `Co-Authored-By` line; plain `git push -u`. Never amend, rebase or force-push.
3. Body: every section of `.github/pull_request_template.md`, criteria ticked with the test that proves each, real test output, limitations, and the attribution line last.
4. Create through REST (GraphQL has been failing):
   `gh api -X POST repos/raunjon/cityflow-product-eng-project/pulls -f title=... -f head=<branch> -f base=<base> -F body=@<file>`
5. Commit the PR link into §7, push, then post `@codex review` as its own comment:
   `gh api -X POST repos/<repo>/issues/<n>/comments -f body="@codex review"`
6. Watch: `direnv exec . ~/.claude/skills/running-a-pr-round/watch-pr.sh <repo> <n>` under Monitor (timeout 1800000, re-arm on expiry). Say you are watching only once the Monitor is running.
7. Stop and hand back to the user.

### 4. A Codex review arrives

1. **Which commit did it review?** Read the summary comment's commit column and each finding's `original_commit_id`. Monitor events arrive out of order: a "Completed" can belong to the previous review. Never write a hash you haven't looked up.
2. Reproduce each finding; look for siblings of the same bug.
3. `PushNotification`, then propose a fix per finding and ask. **Change nothing until the user says to.**
4. On approval: failing test first → fix → full suite → new commit → push.
5. Reply on each thread, as a reply (the `/replies` endpoint has returned 500):
   `gh api -X POST repos/<repo>/pulls/<n>/comments -F in_reply_to=<comment id> -F body=@<file>`
   What changed, which test, that it failed before. Leave threads unresolved.
6. Append `## Review round N` to the PR body (reviewed commit, finding, the user's decision, fix commit, test count), keeping the attribution line last: `gh api -X PATCH repos/<repo>/pulls/<n> -F body=@<file>`.
7. Post `@codex review`; keep watching.
8. Codex finds nothing → tell the user, and ask whether to merge.

### 5. Merge

- Only on an explicit instruction ("Merge it"), or the user merging it themselves. "Looks good" is not one: ask.
- The approval covers the head Codex reviewed. If the head has moved since, stop and tell the user.
- Merge through REST, pinned to that head: `gh api -X PUT repos/<repo>/pulls/<n>/merge -f merge_method=merge -f sha=<full head sha>`. After an error, check state before retrying.
- REST merge fails too → the same merge locally: `git merge --no-ff origin/<branch> -m "Merge pull request #<n> from raunjon/<branch>"`, full suite, `git push origin master`, then confirm the PR shows merged. Say so in the ledger.
- Stacked children of the merged task: retarget to `master` (`gh api -X PATCH .../pulls/<child> -f base=master`) and check their files list holds only that task's changes. Anything that needs a code change on the child branch waits for the user.

### 6. Record (on `master`, after the merge)

1. Stop the Monitor; `git switch master && git pull`.
2. Find turn anchors from the session log, never by counting:
   ```bash
   python3 -I -c "import sys; sys.path.insert(0,'scripts'); from pathlib import Path; import check_decisions as c
   for i,(u,t) in enumerate(c.human_messages(Path('<session.jsonl>')),1):
       print(i,u[:8],repr(t[:80])) if not t.startswith('<task-notification>') else None"
   ```
   The session log is `~/.claude/projects/-Users-raunakjoneja-Documents-Work-Projects-cityflo-takehome/<session id>.jsonl`.
   A rewound or resumed conversation continues in a new log file: find it with `ls -t` on that folder, and give its entries `"session": "<session id>"` so the checker reads them from that log.
3. Append to `decisions.jsonl`, one entry for each of: the task start, every decision the user made along the way (quote their words), each review round, the merge. Fields: `decision`, `quote` (verbatim), `anchor` ("turn N"), `message_uuid_prefix`, `origin`, `status`. If a recommendation was the agent's, `origin` says so.
4. `docs/ui-plan.md`: §7 merged (sha), §5 graph, dependants now branch from `master`, critical path.
5. `python3 scripts/check_decisions.py <session.jsonl> decisions.jsonl` → 0 failures; full suite; one commit; `git push origin master`.
6. Ask which task is next.

## Common mistakes

| Mistake | Instead |
|---|---|
| Ledger entry committed on the task branch during review | Ledger is written on `master` after the merge, covering the whole round |
| Pushing an "obvious" fix because the user is away | Fix locally if useful, but push only after the user approves; say it's ready |
| Reporting "Codex found nothing" from a Completed event | Check that the summary's commit is the current head |
| Guessing the reviewed commit or a turn number | Look both up |
| `gh pr create` / `gh pr merge` failing with GraphQL errors, then giving up or retrying blindly | REST calls above; check state after every failure |
| Browser check against the real actions log | `support-ui-demo` |
| Asking again whether PRs target `develop` | `master`, decided |
