# Lessons

Patterns from corrections, so the same mistake isn't repeated (global CLAUDE.md rule).

## Run-time estimates (2026-11-25)
- **Mistake:** estimated defended runs (L1/L2) from L0 durations; said 3.8 h, actual ~7.5 h.
  The L3 smoke run had already shown denials can lengthen episodes.
- **Rule:** estimate from the closest *measured* condition with the same behaviour (denials,
  reply lengths), and give a range that covers the known risk, not a point.

## Diagnosing slowness (2026-11-26)
- **Mistake:** blamed slow runs on memory pressure (swap) and said so as fact; the main cause
  was the Mac sleeping (pmset log showed idle and maintenance sleep).
- **Rule:** before naming a cause, check every candidate with evidence: `pmset -g log` for
  sleep, per-request tokens/s in server.log, swap and resident memory. Say "likely" until one
  is confirmed.

## Queue scripts in zsh (2026-11-27)
- **Mistake:** `set -- $cond` doesn't word-split in zsh; all 6 runs exited instantly.
- **Rule:** in one-off queue loops, avoid relying on word splitting (use `${x%%:*}` /
  `${x#*:}`), and check the log for the first run actually starting before reporting it.

## Tests that read logs (2026-11-27)
- **Mistake:** read a failed Testcontainers container's logs after it was removed.
- **Rule:** capture logs with a consumer while the container runs.
