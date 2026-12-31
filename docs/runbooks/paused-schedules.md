# Paused schedules: data retrieval is manual

**Paused:** 2026-12-31. The four data workflows no longer run on a timer. Nothing
refreshes until someone runs them. `Test`, `Lint & Typecheck` and `Security` are
unaffected.

## Run manually

From the Actions tab (**Run workflow** button, also on a phone), or:

```bash
gh workflow run scheduled-screen.yml          # screen snapshot (US, CA, IN)
gh workflow run scheduled-buzz-scan.yml       # buzz scan, US
gh workflow run scheduled-buzz-scan-in.yml    # buzz scan, India
gh workflow run scheduled-track-record.yml    # run after the screen has committed
```

Wait for each run to finish before starting the next. They all push to `main`.

## While paused

- The hosted dashboard shows the last committed snapshots, so its data gets older.
- The forward track record (ADR-068) gets no new entries for days nobody runs it.
  It is append-only evidence, so treat the gap as a gap.

## Failure that led to this

`Scheduled screen snapshot` failed on every run from 2026-12-15 to 2026-12-31 with
`cannot pull with rebase: You have unstaged changes`. The screen writes to the
tracked `data/recommendations.db`, and the `git pull --rebase` added to the commit
step on 2026-12-14 refuses to run with that file modified. The commit step now
runs `git restore .` first.

## Open items for next session

1. Run the screen manually once and confirm it commits and pushes.
2. Decide whether each schedule comes back or stays manual. To restore one,
   uncomment its `schedule:` block.
3. Decide whether the screen's writes to `data/recommendations.db` should be kept.
   They are discarded today, as they were before 2026-12-14.
4. Actions warns that `checkout@v4`, `setup-python@v5` and `setup-uv@v4` target
   the deprecated Node.js 20. Upgrade them.
