@AGENTS.md

Claude owns this repo: plans, writes code or reviews worker code, runs studies, makes final calls,
and is the only one who commits. Reply to the owner in plain Chinese; files and commits in English.

## Current state (keep updated)
- 2026-12-11: project created. Plan drafted (`research/PLAN.md`). GitHub: github.com/ReinCheng/ust-exec
  (public, owner 2026-12-11); commit and push after every step; author = ReinCheng noreply. Next: WP0 book rebuild for ZN on MBO data.
- 2026-12-11: owner described the desk algo (B0, parameters private in `private/`); asked for the best
  way to beat it. Synthesis `research/BEAT_OBI_2026-12-11.md` (two Claude researchers; Codex, Grok,
  Antigravity out of quota; Gemini app not reached). Top 3: depletion-race cross rule, miss handling
  (keep priority, join on low reversal odds), richer signal. Reasoned gain +0.04-0.12 tick/order in
  replay, about half live; untested. Next: faithful B0 replay on MBO, then paired tests.
- 2026-12-12: WP0 done (book matches bbo-1s 100%; FIFO replay `src/ustexec/sim.py`). Faithful B0 on 17 dev
  days, 5 contracts: `research/B0_REPLAY_2026-12-12.md`. B0 costs 0.04-0.09 tick vs arrival mid; a
  next-move oracle bound leaves only 0.03-0.06 tick of room; only a higher threshold helps (ZT, ZF clear).
  Test days untouched. B0 parameters live only in `private/desk_algo.toml`.
- 2026-12-12: paused by the owner after the B0 replay. Resume with the fine threshold map, the depletion-race
  predictor, pre-registration and one read of the test days.
