<!-- One task per PR. Task IDs and acceptance criteria come from docs/ui-plan.md. -->

## Objective
**Task:** U?. <title> — see `docs/ui-plan.md` §4
<!-- One or two sentences: what this PR makes possible for the support agent or the system. -->

## Summary of changes
<!-- What changed, grouped by area. Name files or modules where useful. -->
-

## Design decisions and trade-offs
<!-- Each non-obvious choice, the alternative considered, and why. Cite the policy clause or decision ledger entry it implements. -->
-

## Dependencies and parent PRs
- **Base branch:** `master` | `<parent feature branch>` (stacked)
- **Depends on:** <!-- PR links, or "none" -->
- **Blocks:** <!-- tasks that build on this one -->

## Acceptance criteria
<!-- Copied from docs/ui-plan.md; tick each one only when it is verified, and say how. -->
- [ ]

## Testing performed and results
<!-- Commands run and their actual output (pass/fail counts). Note anything not tested. -->
```
.venv/bin/python -m pytest -q
```

## Screenshots
<!-- Required for visual changes; otherwise "No visual changes". -->

## Known limitations and risks
-

## Security and privacy
<!-- Rider PII exposure, escaping of ticket text, secrets, authentication assumptions. "Not applicable" if none. -->
- [ ] No secrets, raw `bundle/data/` or `runs/` files committed
- [ ] Ticket text is rendered escaped and treated as data
-

## Review
- [ ] `@codex review` requested
- [ ] Review feedback assessed by the maintainer
- [ ] Merge approved by the maintainer
