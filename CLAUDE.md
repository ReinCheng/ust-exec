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
- 2026-12-12 evening (owner resumed): data pulled to 12-11 (MBO 32 weekdays). B0 cost curve 1k-50k DV01
  (`research/b0_cost_curve_2026-12-12.csv`, figure): 0.008-0.024 bp at 1k, 0.012-0.034 at 10k, 0.026-0.092 at
  50k, before fees. Brainstorm with Codex 6.3 Astra, ChatGPT DR, Gemini DR, Fable 5.2, Grok:
  `research/BRAINSTORM_2026-12-12.md`. Consensus 25-35% realistic, 50% only for ZT/large orders. Next: no-code
  runs (never-cross, theta grid by size, latency), simulator fixes (IOC loop, re-join timing, ZT pro-rata),
  attribution, then ideas 1-3; Antigravity retry queued.
- 2026-12-12 night: owner's goal = the best algo this data supports, iterate until confident (latency 0.5-1 ms,
  no fees). Waves: wave1 (all rule ideas), wave1b (slicing combos), race model (filter), wave3 (rest behind).
  Slice overfill bug fixed in 1f3feeb: ALL slicing results before it are invalid; re-run chain writes
  runs/{wave1b,wave3,wave1fix,race,latency}. Hostile reviews (Codex 6.3 Astra, Fable, Grok) in runs/review1/.
  Cross-validated aggregate (pre-fix) was 32%; must be recomputed.
- 2026-12-12: BENCHMARK (owner): execution cost is measured against the arrival top-of-book weighted mid
  (microprice = (bid x ask size + ask x bid size)/(bid size + ask size)); arrival mid is secondary
  (`USTEXEC_BENCH=mid`). Test read: B1 wide_never 20.4% [9.1, 29.4] FIFO, ZT 49.7%
  (`research/TEST_RESULT_2026-12-12.md`). Optimal-control research by Fable, Opus x2, Codex in progress.
- 2026-12-13: VERIFICATION after the owner doubted B1 (`research/VERIFY_2026-12-13.md`). B1 > B0 stands only
  for small orders (<= ~2.5k DV01) under every fill rule; for >= 10k the sign depends on the lone-quote
  (crossing-add) fill rule (72% of B1's large-order fills) and on no impact. B1's edge vanishes when parents
  are informed (side agrees with the next-minute move ~75-80%). Two replay defects that handicapped B0
  fixed (8b5adef: per-order liquidity ledger, re-join timing). Test-day erratum re-run in `runs/test_fixed`.
  Do NOT describe B1 as "the optimum" or "confirmed 20%" without these qualifications.
- 2026-12-13: live A/B plan for small orders written at the owner's request
  (`research/LIVE_AB_PLAN_2026-12-13.md`; analysis `scripts/live_ab_analysis.py`, power
  `scripts/live_ab_power.py`). Recommended: split each parent into a B0 half and a B1 half; 4,000 pairs
  (FIFO) and 1,000 (ZT). The desk runs it; Claude never places orders. Test-day erratum: 19.2% [7.0, 28.3].
- 2026-12-13 (owner): CANNOT share desk data or live results; the optimum must come from BACKTEST alone.
  Lone-quote fills are now calibrated on real orders (`scripts/depletion_curve.py`, `Policy.lone_kappa`,
  `research/CALIBRATED_2026-12-13.md`): B1 beats B0 by 30/25/20/14/5/-6% at 1/2.5/5/10/25/50k DV01 (FIFO, dev
  days), so B1 holds to ~10k and nothing simple beats B0 at 50k. Owner then asked for more subagents, each
  required to beat B1: five studies in worktrees (cross-market, large orders, L3 signals, cost anatomy,
  ZT pro-rata), brief `private/briefs/beat_b1_2026-12-13.md`, common scorecard `scripts/beat_b1.py` (four
  fill-rule worlds; references in `runs/base`; per-symbol cache `runs/cache/mbo`). Claims are re-run by
  Claude before any test-day read.
- 2026-12-13 late: the five studies are in (`research/FOLLOW_2026-12-13.md`). Four FAIL with evidence
  (cost anatomy, ZT rule, L3 signals, cross-market). Large orders found the **follow step** (after 200 ms
  at a price better than every other order on its side, re-join the real touch; `follow_ms=200,
  follow_alone=True`; sets `follow`, `adverse`). Fill worlds now: full, no advance, RK (central), R0, and
  ADV (adverse-only stress, look-ahead in the fill model; `Policy.lone_adverse`). R0 = ADV for a rule that
  stays. Pre-registered test read (`research/PREREG_FOLLOW_2026-12-13.md`, third look): H1 PASS (B0 + follow
  not worse than B0 in any world), H2 PASS (B1 + follow beats B1 in full / no advance / RK); in ADV
  B1 + follow is worse than B1 at 1k-10k and worse than B0 from 5k up, and it fails the scorecard's tail
  criterion on dev. Real orders
  (`scripts/lone_fate.py`): alone at the best price lasts 0.1 ms median, never 200 ms; larger remnants are
  joined two times in three. Reading: <= 2.5k B1 (5k break-even in the lower bound on test days); >= 10k
  add the follow step, B1 + follow best estimate, B0 + follow no-regret. Tables: `scripts/world_table.py`.
  Do NOT call B1 + follow "confirmed": it turns on the adverse-only world and has no market impact.
- 2026-12-13 (owner): asked whether execution should use order-book imbalance at all (answer: drop the
  imbalance cross for <= 2.5k DV01, break-even to 20% at 5k, undetermined from 10k), then for a notebook
  that shows each order being worked. Built `notebooks/order_lifetime.ipynb` (random or hand-set order;
  per rule a timeline of the book, weighted mid, child orders, crosses, fills, queue; a book stepper with
  a slider), on `src/ustexec/lifetime.py` (trace; refuses non-development days), `lifeplot.py` (Plotly),
  `rules.py` (named rules and fill worlds, shared with `scripts/replay_b0.py`). Simulator hooks
  (`run(trace=, observer=)`) only read: results identical on 30,240 orders (four replays, before and after). The notebook is committed
  WITHOUT outputs (its figures draw the desk's threshold and stop); `scripts/scan_secrets.py` refuses a
  notebook with outputs. Seen in one traced order, not studied: two joins were queued on the book of the
  exchange event that came just after their due time (behind lots added in it); if general it is one
  event of conservatism. Not changed. Still open, owner has not answered: whether to add the follow
  step to the live A/B plan.
- 2026-12-13 (owner): asked for the conclusions and backtest assumptions to be written up and verified by
  Codex gpt-6.3-astra, then by Grok and Antigravity too, all at extra-high effort; said "do not cross"
  is too simple to be the best plan. `research/CONCLUSIONS_2026-12-13.md` (revised) and
  `research/VERIFY_CODEX_2026-12-13.md` (the three reviews plus Claude's re-runs). THIS SUPERSEDES the
  readings in the two entries above. Outcome: tables reproduce (0.05 pp); 2,258 fills reconcile to raw
  data. But: B0 and B1 cost the same on 95% of small orders (B1 +3%, -2%; mean 0.01 tick; B0 4-5 s
  faster); WITH A DEADLINE THE RANKING REVERSES (B0 - B1 at 1k: -0.019 tick at 10 s, -0.008 at 30 s,
  ~0 at 60 s, +0.008 at 120 s; `scripts/deadline_check.py`); C1's break-even argument was a maths error
  (withdrawn); "B0 + follow never worse" false by size (test 5k-10k) and its gains come from the fill
  model refusing a lone fill then allowing a cross at the same price: FOLLOW STEP NO LONGER RECOMMENDED
  LIVE (the open question about adding it to the live A/B plan is moot); "nothing beats B1" withdrawn.
  A repaired B0 (limit cross, fast re-join) gains only 3-5%. Exploratory, dev days, unregistered: B1 then
  B0's cross after 25% of the time allowed is never worse than the better fixed rule and beats both at
  60 s (+0.004 tick). Current reading: B1 only for <= 2.5k, patient (>= 2 min), uninformed orders, to be
  confirmed by the desk's own split test; B0 for urgent orders; 5k and >= 10k undetermined. Record-keeping
  gaps disclosed (test window grew from 12-04 to 12-11 before the first read; B0's cost on test days seen
  before B1 was registered). `scripts/scan_secrets.py` now also refuses a line that states a desk
  parameter. NEXT (needs the owner): how long a small order may take; then build crossing by time left
  (threshold falls as the deadline nears), pre-register, new data for any test read. Do NOT say "do not
  cross is the best plan"; do NOT recommend the follow step.
- 2026-12-13 evening: CROSSING BY TIME LEFT explored on development days, without waiting for the
  owner's time budget (`research/TIME_LEFT_2026-12-13.md`, `scripts/time_left.py`, three grids in
  `runs/time_left`): time allowed drives cost (0.30 tick at 10 s, 0.17 at 30 s, 0.10 at 60 s, 0.05 at
  120 s, 0.03 at 300 s) far more than the rule. CANDIDATE (B1 plus `Policy.cross_stages`): no cross
  while > 45 s are left, B0's threshold from 45 s, B0's minus 0.1 from 20 s. All 17 dev days, timer
  on: never worse than the better of B0 and B1 in 48 of 48 cells (RK and R0, 1k/2.5k/5k, deadlines
  10-300 s); all-deadline saving +0.0038 to +0.0045 tick (intervals above zero in all six
  world-size cells); half-sample choice +0.0038; weakest cell R0 5k at 60-300 s (lead over B0 inside
  noise). Neighbours: urgent 30 s worse, main 60 s same, a third stage (B0's minus 0.2 in the last
  5 s) +0.0005 [+0.0004, +0.0008]: a variant for the pre-registration. `Policy.timer` (opt-in) takes
  timed decisions at the first exchange event after their time; without it the deadline sweep was
  0.3-0.6 s late at the median; effect on B0 - B1 <= 0.0001 tick. Small effect, chosen in-sample:
  do NOT call it confirmed. NEXT: pre-register candidate + variant under the desk's real deadlines,
  one read on data after 12-11 (a data pull needs the owner's OK); queue position; sizes >= 10k.
  When stopping a replay, kill its worker processes too (a stopped run's workers wrote stale
  parts); long replays on mains power.
- 2026-12-13 night: OWNER'S TIME BUDGET = "several minutes or more" for a small order (no exact
  figure). In that regime (`TIME_LEFT_2026-12-13.md` section 5, `time_left.py prereg-table` and
  `regime`): 0.4% of B1 orders are open after 5 min, the candidate is B1 to 0.0001 tick, and the
  live question is B1 against B0 (+0.0096 tick [+0.0051, +0.0144], mean of 2-30 min, 1k-5k, RK;
  15 of 17 days). Cost breakdown at 30 min, 1k, RK: B1's cost (0.027) sits in the 3.1% of orders
  that end >= 1 tick worse (+0.047); B0's cross cuts them to 2.1% (worth 0.016) and pays 0.028 on
  the rest; same cost on 95.4% of orders; the cheaper of the two per order (hindsight) = 0.0103,
  a CEILING of 0.017 tick for any "cross only when it pays" rule. PRE-REGISTERED, not read:
  `research/PREREG_TIME_LEFT_2026-12-13.md` (H1 vs B0 at 2-30 min, H2 = B1 at 5-30 min, H3 vs
  both at 30-60 s; 18 sessions 2026-12-14..2027-01-15 without 12-24..01-01; `prereg-run` refuses
  test days). No data after 12-11 exists in the folder; a pull needs the owner's OK and a quote.
  NEXT: the expensive 3% (what separates orders where the cross saves a tick from those where it
  costs one), development days only; then sizes >= 10k.
- 2026-12-13 night (owner): "why is B1 better, is the imbalance misleading?" -> `scripts/why_b1.py`
  (+ `why_b1_page.py`): rule NX = B0 without the imbalance cross (identical until B0's first cross).
  Of 4,738 B0 crosses (1k, RK, 30 min, dev): price moved exactly 1 tick before NX finished 88.1% ->
  same price 99.8%; never moved 6.4% -> waiting 1 tick cheaper; ran 2+ ticks 5.5% -> crossing
  cheaper 75%. Signal is right, but a 1-tick move is what the cross pays; the cross wins only on
  2-tick runs. Cross costs 0.0092 tick/order [0.0040, 0.0144]; B0 0.0388, NX 0.0296, B1 0.0273.
  The interactive page (`runs/why_b1/why_b1.html`) is PRIVATE: never commit it (calibration curve +
  accuracy at the cross moments would let a reader estimate the threshold).
- 2026-12-14 00:20 CHECKPOINT (stopped by the usage limit, work unfinished, NOTHING COMMITTED). Owner
  (12-13 night): B1 still too simple; asked whether the earlier multi-AI aggregate also lost to B1
  (answer: yes, after the slicing bug fix the surviving combination was B1 itself) and for a new deep
  research round with ChatGPT and Gemini; then doubted that the ChatGPT report had been read (sent a
  screenshot as proof) and sent their own Gemini report (share link, read once, NOTES NOT WRITTEN,
  its five-step checklist only partly run). Notes: `runs/deep_research_2026-12-13/`
  (`chatgpt_notes.md`, `gemini_mine_notes.md`, `chatgpt_report_done.jpg`). All three reports and a
  literature agent agree: the edge is queue priority, own-book crossing signals are exhausted at 1 ms.
  Done on development days (56,576 paired orders, 1k, timer on): selective crossing with 20 causal
  features FAIL (`scripts/select_cross.py`, out-of-fold value ~0, hindsight ceiling +0.016);
  slower passive variants hold/behind/short-queue FAIL (+0.001 to +0.003 worse than B1);
  scheduled-release audit (08:30/10:00/13:00/14:00 NY): 2.6% of B1's bad tail, <= 0.001 tick/order.
  NEW CANDIDATE, UNVERIFIED: "fresh level" (`Policy.fresh_wait_s`, `Sim._new_level`): do not join
  the queue present at arrival; wait unposted for a level that has just formed on our side, join it,
  then behave as B1. fresh300 minus B1 at 1 ms: RK -0.0137 [-0.0179, -0.0091], R0 -0.0146, full
  -0.0135, 2.5k -0.0116, 5k -0.0095 (RK) / -0.0119 (R0), all four contracts, 15-16 of 17 days.
  BUT LATENCY-SENSITIVE: at 5 ms -0.0030 [-0.0070, +0.0011] (B1 itself costs 0.0353 at 5 ms against
  0.0246 at 1 ms). The replay orders the queue by receive time, not exchange time, which favours a
  join made 1 ms after a level flips. In-sample, three definitions tried. Do NOT call it confirmed
  or recommend it. Also implemented, results pending: "hold place" (`Policy.hyst_s`, `hyst_front`;
  Gemini's hysteresis), variants `hyst*` in `scripts/patience.py`, which also has `markout`.
  Still running or just finished on disk: `runs/fresh` (20 ms run, `pubdelay.log`), `runs/hyst`
  (RK, R0), reviews `runs/review_fresh/codex_astra.md` and `runs/20261214-000049-14008_review-fresh/`
  (Grok, Antigravity), run in a copy without `private/`. Uncommitted: `src/ustexec/sim.py`,
  `scripts/patience.py`, `scripts/select_cross.py` (ruff and mypy pass, pytest NOT run,
  `research/trials.csv` NOT updated). NEXT: read those outputs; latency grid 0.5/1.5/2/3 ms;
  `patience.py markout`; noadv world; notes and checks for the owner's Gemini report (latency
  sweep, regime and tail table, informed parents); log trials; research note; pytest; commit; only
  if it survives the reviews: pre-register, one read.
- 2026-12-14 03:15 CHECKPOINT (work in progress, NOTHING COMMITTED YET; numbers in
  `runs/hold/FACTS_2026-12-14.md`). THE REPLAY HAD TWO CLOCKS MIXED: it queued our order by the
  feed's receive time, so orders the exchange had handled before ours but published later stood
  behind ours. Fixed as an option: `run(ts_event=...)` / `patience.py ... exch` (exchange clock;
  the default receive clock is bit-identical to before). On the exchange clock (17 dev days,
  56,576 paired orders, 1k, RK): B1 0.0361 tick (was 0.0246), B0 0.0461, B0 - B1 +0.0100
  [+0.0072, +0.0131], B1 cheaper on 17 of 17 days: B1 > B0 for small patient orders STANDS.
  "Fresh level" was mostly a clock artefact (-0.0137 -> -0.0046 [-0.0087, -0.0003]): NOT a
  candidate any more. NEW CANDIDATE "hold place" (`Policy.hyst_s`, `hyst_front`,
  `hyst_settle_ms`; variant `hyst180q25`): B1, but when the market stands exactly one tick away
  from the resting order, keep the order and its queue place (up to 180 s, and after 50 ms only
  while the lots ahead are <= 25% of the day's average touch size) instead of chasing. Minus B1:
  -0.0114 [-0.0151, -0.0077], 15 of 17 days, t = -5.8, family-adjusted p 0.001 over 64 variants;
  same in R0 (-0.0111), with no arrival credit at all (-0.0115), strict fill eligibility
  (-0.0115), sizes 2.5k/5k/10k (-0.0115/-0.0118/-0.0111). Two halves: a 50 ms debounce (-0.0055)
  and the queue-conditioned hold without it (`hyst180q25s0`, -0.0065, light tail). Mechanism
  measured: on the fair clock B1's re-join lands behind 133 lots (median) instead of 49 and
  arrives marketable more often. COSTS: orders ending >= 2 ticks worse 1.9% against 0.4%, 25%
  longer; no gain in the first hour, in fast markets, for ZN alone (-0.006, not significant), or
  when the side agrees with the next-minute move ~65-70% of the time; on the old receive clock
  the gain is -0.0014 (nothing), so IT DEPENDS ON THE DESK'S REAL LATENCY from exchange event to
  order arrival. B0 + hold is worse than B0. Three hostile reviews (Codex 6.3 Astra, Grok,
  Antigravity; `runs/review_hold/`, `runs/20261214-023725-22579_review-hold/`): all "likely real
  but overstated"; their checks done so far: timer look (exact wake-ups: -0.0119, no artefact),
  decide-on-landing (0 orders change), aggressor fill records (0.2% of lots wrongly credited,
  effect 0.0001), strict eligibility, no-arrival-credit world, B0/B1 two-by-two (the cross costs
  0.0099, the step inside is worth <= 0.0003), family-wise p. Do NOT call hold place confirmed:
  in-sample. New options, all off by default: `wake_exact`, `coalesce`, `skip_aggr_fills`,
  `Policy.hyst_kind/hyst_n/hyst_imb/lone_needs_front`. New scripts: `scripts/hold_stats.py`
  (pair, family, prereg), `scripts/regime_table.py`, `scripts/patience.py prereg`. STILL RUNNING
  (chains 6 and 7 in `runs/hold/chain*.sh`, logs beside): latency sweep 0.1-20 ms and packet
  coalescing (`runs/lat`, `runs/sched`), receive-clock decomposition, worlds ADV/noadv/full, R0
  set, deadlines (`runs/hold3`), markouts, selective crossing with queue position (`runs/selq`).
  NEXT: read those; write `research/BEYOND_B1_2026-12-14.md` (with the owner's Gemini report
  answered point by point; notes in `runs/deep_research_2026-12-13/`); log trials; commit; then
  `research/PREREG_HOLD_2026-12-14.md` (primary hyst180q25, exchange clock, exact wake-ups,
  aggressor fills skipped) committed BEFORE one read of the 13 test days
  (`patience.py prereg runs/prereg_hold_test test`).
- 2026-12-14 04:20 THE REGISTERED TEST READ IS DONE: DO NOT READ THE 13 TEST DAYS AGAIN FOR THE HOLD
  FAMILY (`runs/prereg_hold_test/RESULT.txt`; registration dff5975, pipeline unchanged). Primary
  cell (RK, 1k, exchange clock), 43,264 orders: **H1 hold at the front minus B1 = -0.0023
  [-0.0049, +0.0008], 10 of 13 days, p 0.17: FAIL. H2 with the 50 ms wait = -0.0020 [-0.0057,
  +0.0020], 8 of 13: FAIL. H3 B0 minus B1 = +0.0087 [+0.0063, +0.0110], B1 cheaper 13 of 13:
  PASS.** Development values were -0.0065, -0.0119, +0.0100. Receive clock: H2 rule +0.0094
  (worse on 13 of 13 days); the wait alone +0.0013 (exch), +0.0139 (recv): the wait is dead.
  Unconditional hold +0.0131 (was -0.0119). By contract H1: ZF -0.0104 and ZN -0.0053 repeat,
  ZB -0.0011, UB +0.0078 (reversed); FOMC days +0.0017 against -0.0030. Tail cost repeats (1.30%
  of orders >= 2 ticks worse against 0.36%). READING: B1 stays the reference for small patient
  orders and saves about a fifth of B0's cost on the exchange clock (not 30%: every earlier cost
  was 21-39% too low on the receive clock); NOTHING BEYOND B1 IS CONFIRMED; hold place NOT
  recommended. Leads for NEW data only (fixed before the read, not registered hypotheses): hold
  at the front in ZN/ZF only; 40% front fraction (`hyst180q40s0` -0.0041 [-0.0068, -0.0010]);
  fresh level (`fresh300` -0.0069 [-0.0111, -0.0028] on test days, gone by 5 ms latency on dev).
  Also done on dev: neighbours of the H1 rule smooth (`runs/s0`), latency 0.1-5 ms (front rule
  flat at -0.006), front rule in NOX -0.0079 / strict -0.0065, deadlines (worse than B1 at 2 min),
  selective crossing with queue place FAIL (cross loses from every queue place), markouts agree.
  COMMITTED 2026-12-14 morning: `research/BEYOND_B1_2026-12-14.md` (the whole round, sections 1-12),
  `scripts/hold_episodes.py`, `scripts/beyond_b1_page.py` (page `runs/beyond_b1/beyond_b1.html`,
  private, rebuilt with the test read and inspected), trial ids `EXEC-BEYOND-*` (30 rows). Last
  development rows: frozen 5k cell H1 -0.0063 / H2 -0.0122 / H3 +0.0089; frozen receive-clock cell
  H1 -0.0056 / H2 -0.0016 n.s. / H3 +0.0118; 10k H1 rule -0.0060; latency 20 ms H1 rule -0.0054,
  fresh300 +0.0033 n.s.; on the receive clock any wait before the place is checked removes the gain.
  Do NOT pick the variant that would have passed and call it confirmed.
- 2026-12-14 evening: COMPLETE STRATEGY DELIVERED (`research/STRATEGY_2026-12-14.md`; registration
  `research/PREREG_STRATEGY_2026-12-14.md`; private page `runs/playbook2/playbook.html`; trials
  `EXEC-PLAY-*`). THIS REPLACES THE 08:05 AND 09:40 CHECKPOINTS. The rule **B2**
  (`ustexec.rules.b2`): B1 + crossing by time left (B0's threshold from 45 s left, -0.1 from 20 s,
  -0.2 from 5 s, sweep at the deadline); an order above 7.5k DV01 with 5 minutes or more shows 5k
  clips (next clip a new order at the touch) with a pace (done by 80% of the time, 20 s turns);
  such an order with 45 s to 5 minutes is worked by B0 as it is; desk's stop unchanged. Large
  parents likely on the side of the coming move (side right >= ~60% over 5 min): B0. ZT < 30 s:
  B0. Tested and NOT adopted: B0C (B0 with a 10k cap; = B0 within 5% once volume is conserved),
  B2w (5 ms wait before the next clip; dearer in the harsh world), 2.5k clips (cheaper, more tail),
  the follow step. RESULTS (17 dev days, ticks a lot, B2 vs B0, 30 min): small 1k -21% (the part
  confirmed on test days), 5k -15%; large as replayed 10k -28%, 25k -49%, 50k -63%; WITH TRADED
  VOLUME CONSERVED (new stress `Policy.conserve` = the reviewers' main point; level holding)
  central world 10k -10%, 25k -24%, 50k -38% (5 min: -8/-18/-25%); 50k kind world -48%, harsh
  -5%; harsh world 10k +15%, 25k +8% (dearer than B0). Half-cost test fails once volume is conserved. No reaction to
  adverse moves pays. Real orders that hide size (icebergs, re-sent chains) are run over less
  (not causal). Three reviews (runs/review_playbook, runs/20261214-091451-57877_review-playbook):
  real defects fixed (pace look-ahead at the next event, in-flight join after a full fill, stats);
  B0 counting its own size is not a handicap (+0.0039 if left out); the stranded-order handicap of
  the central world is measured (B0+follow -17% conserved) and smaller than the clips' saving.
  Cells replayed before the final B2/B0C definitions were relabelled exactly
  (`playbook.py relabel`; old files in runs/playbook2/old). Registered for FRESH sessions only
  (2026-12-14..2027-01-15 without 12-24..01-01; H1-H3 = B2v minus B0 at 50k/25k/10k, Holm); the
  13 used test days are refused in code. A data pull needs the owner's OK + quote; a live split
  test needs ~3,500 50k parents per arm. Do NOT present the replay's 50-63% as a live expectation;
  do NOT call B2's large-order part confirmed; the fill world decides its size.
- 2026-12-14 night: ARRIVAL SAMPLING + SWARM (development days only). Tick arrivals (`scripts/ticks.py`; modes
  trade, move, trade10, move10 in `playbook.py run` and `time_left.py prereg-run`; trade ticks stamped at the
  END of the exchange event, the first version inside the event halved the small-order saving):
  `research/ARRIVALS_2026-12-14.md`. Ranking holds for ZN/ZF/ZB/UB under every sampling (>= 5 min: small 10-27%,
  large conserved central 8-38%); 30 s costs fall ~2/3 on ticks and B2 = B0 there; ZT's small-order saving
  VANISHES on mid-change ticks (1k 57% -> 14% n.s., 5k 43% -> -1%). Registrations: Amendments 1-3 (12-14 =
  look day, 17 sessions 12-15..01-15; tick read `move` with H1m-H3m; `move10` reported; order-weighted sign
  test for tick reads; small-order tick reads on the exchange clock; dev values appended: large H1m-H3m pass,
  small H1m/H2m pass, H3m FAILS). New sim option `run(recv_since=True)` (default off): the time-left stages
  compared exchange time with receive-time arrival; it made B2 look 1-2% dearer at 30 s on ticks.
  SWARM (owner: "swarm it"; spec `runs/swarm/SPEC.md`; note `research/SWARM_2026-12-14.md`): NOTHING BEATS B2.
  adv (logistic/LightGBM/MLP): run2 AUC 0.65 -> 0.875 but no crossing rule beats B2 (best -0.0001, 7/17 days);
  Codex gpt-6.3-astra: LightGBM beats CNN-LSTM and TCN on every target; urg: direction skill is mostly
  mid -> weighted mid, no urgency rule beats B2; qh: calibrated hazards, ~0.001 at 30-60 s only = B2's
  time-left cross refined; clip: T5v (clip = 5% of median touch) -0.0142 [-0.0172, -0.0112] vs B2v at 50k
  30 min (17/17 days, harsh -0.0281) at a tail cost (4.2% >= 2 ticks vs 2.9%): the round's one candidate,
  to be added to the registration by amendment after code review, before the fresh read; viz:
  `scripts/viz_order_movie.py` (private pages runs/viz/). Red team (Antigravity) found two sim traps
  (B2's stages return before race_q; non-TOB events skipped) and the stage-clock issue; Grok and Gemini
  DR: no evidence deep models cut execution cost. Summary of the whole project: `research/SUMMARY_2026-12-14.md`;
  cost curves `research/cost_curves_2026-12-14.csv` (page runs/curves/cost_curves.html).
- 2026-12-14 night (owner: "get a quote"): `research/DATA_QUOTE_2026-12-14.md` (script
  `scripts/quote_fresh_mbo.py`, metadata calls only, nothing downloaded). The registered
  sessions (17 after Amendment 1; MBO, 8 roots front+second) are USD 0 inside the plan's free depth window (33 days back
  on 12-14); a missed session ~USD 1.68/GB, ~USD 2.3-3.9 each. Plan: pull with ust-alpha's
  `databento_download.py --wave D` ($0 guard) after 12-23 and on 2027-01-16 (or weekly).
  Owner approved WEEKLY pulls: app scheduled task `ust-weekly-data-pull` (Sundays ~10:30 NY) runs
  `scripts/weekly_pull.sh` (waves D+B at $0, ust-alpha norm/flow, `scripts/fresh_status.py`). First
  pull 2026-12-14: all $0, 0 of 17 sessions yet (18 before Amendment 1). Never write runs/fresh_days.txt before all 17 are in.
- 2026-12-15 early: LOOK DAY 2026-12-14 replayed with every registered cell (SUMMARY section 9,
  commit 0666046): B2 cheaper than B0 in every reported cell, all inside the development range;
  harsh world 50k with 5 min again the weak cell. That day's MBO (pulled early to a scratch folder)
  has a few hundred records with ts_event > ts_recv; capped for the look day only (runs/look/NOTES.txt).
  A PRIVATE study runs under `private/` (git-ignored; never commit or publish anything from it;
  since 2026-12-15 the owner allows Codex, Grok and Antigravity to read it; its notes live there). Side tracks started 04:05 (workflow exec-side-tracks):
  simulator trap fixes as opt-in options on branch `simfix-2026-12-15` (worktree
  ~/Desktop/ust-exec-simfix; review before merging), T5v review (done: NOT registered, `research/T5V_REVIEW_2026-12-15.md`; no amendment drafted), untested review ideas
  (`runs/ideas/{large,zt,death}`), completeness audit (`runs/audit/OPEN_ITEMS.md`). Trial rows from
  these land in `runs/*/trials_rows.csv` and must be appended to `research/trials.csv` before commit.
- 2026-12-15 morning: side tracks S1-S1c merged, each written by Codex gpt-6.3-astra in the worktree
  ~/Desktop/ust-exec-simfix and reviewed by Claude: opt-in simulator options `stage_race`,
  `every_event` (34e0535), `lone_level_share`, `recheck_hold`, `rules.b2(clip_lots=)` (946ecb9);
  registration safety (this commit): Amendment 4 to both registrations (cap of `ts_event > ts_recv`
  with refusal limits, `USTEXEC_CAP_TS_EVENT=1`), `scripts/fresh_read.py` enforces the registered
  session list and one read per registration and arrival mode, `verdict()` uses the weighted sign test.
  Golden tests keep every default bit-identical. 17-day measurements with the real parameters:
  `runs/simfix/full_real.log`, `runs/simfix/conserve_real.csv` (results go into a research note).
  S2 T5v review: not registered (`research/T5V_REVIEW_2026-12-15.md`). S6 Grok audit fixes 3ff53bc.
  Next side tracks: S3 large-order ideas, S4 ZT rule + implied liquidity, S5 level-death filter.
- 2026-12-15 evening: the PRIVATE study (details only under `private/`) ended with one pre-registered
  holdout read that FAILED for its combined candidate; only a weaker single lead remains, to be tested on
  new data or by the owner's own live split test. Nothing from it is in the public repo.
