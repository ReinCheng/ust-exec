# Inventory of every approach, read and fix (appendix to SUMMARY_2026-12-14.md)

Compiled on 2026-12-14 by a Claude subagent from the research notes and CLAUDE.md, at Claude's request; spot-checked by Claude against the source notes (test reads, clock fix, ZT matching, approach numbers). Numbers are quoted as written in each note; where two notes disagree both are listed.


## 1. Approaches table

Files are in `research/` unless marked *(root)*, which means the repository root. Names are shortened: the date and `.md` are dropped (`BEYOND_B1` means `BEYOND_B1_2026-12-14.md`).

Units follow each file. "Cut" means % below B0's cost. "mbp" means thousandths of a bp. "Tick" means ticks per order, or ticks per lot where STRATEGY says so. "RK/R0/full/PR/ADV" are the fill worlds (section 3). The 12-12 to 12-13 results are on the receive clock; 12-14 results are on the exchange clock unless marked. Worker summary CSV/TXT files are cited where the markdown only names a result.

**A. Baselines, bounds and B0 variants (12-12; benchmark was then the arrival mid)**

| Approach | What it is | Development-day result | Test / registered result | Status | File(s) |
|---|---|---|---|---|---|
| Cross at once (`cross_now`) | Market order at arrival | 0.508-0.518 tick by contract; wave1 mean cut -612.8%; exchange clock 0.5015; 0.50 (STRATEGY §4), 0.502 (§6.1) | — | reference | B0_REPLAY, wave1/summary.txt, BEYOND_B1 §3, STRATEGY |
| B0 faithful replay | Desk rule: rest at touch, imbalance cross, re-join after miss, stop | All sizes: ZT 0.093, ZF 0.071, ZN 0.036, ZB 0.050, UB 0.063 tick; ZN at 2 ms 0.042. Cost curve: 0.008-0.024 bp at 1k, 0.012-0.034 at 10k, 0.026-0.092 at 50k (32 sessions, test days included). Exchange clock, 1k RK: 0.0461 | Exchange clock, test days: 0.0422 | reference | B0_REPLAY, BRAINSTORM, b0_cost_curve_2026-12-12.csv, BEYOND_B1 |
| Next-move oracle | Look-ahead diagnostic that crosses only before an adverse move | ZT 0.033, ZF 0.020, ZN 0.007, ZB 0.005, UB 0.002 tick; room 0.029-0.060; 79-89% of orders cost the same as B0; wave1 mean 33.0% | — | diagnostic bound only | B0_REPLAY, wave1/summary.txt |
| Threshold grid (θ+0.03/+0.05/+0.08, θ-0.05/-0.10) | Stricter or looser imbalance trigger | θ+0.05 gain (t, days better): ZT 0.029 (8.6, 100%), ZF 0.014 (4.4, 82%), ZN 0.004 (1.8, 71%), ZB 0.005 (1.6, 53%), UB 0.008 (3.1, 76%); lower θ worse in every contract. wave1 mean cut: th+0.03 5.6, th+0.05 3.7, th+0.08 1.7%. Calibrated FIFO by size: θ+0.05 12.5/9.4/7.3/3.9/3.3/-2.1; θ+0.05 + improve 18.1/14.3/11.6/7.3/4.3/-1.9 | never registered | superseded by B1 ("lies between B0 and B1", C8) | B0_REPLAY, wave1/summary.txt, CALIBRATED §3, CONCLUSIONS |
| Keep old order after a miss (`keep_on_miss`) | Keep FIFO priority after the far side is lifted (BEAT_OBI rank 2) | worse than B0 in every contract | — | failed | B0_REPLAY, trials.csv |
| Absolute far-queue triggers (`size_k1.5`, `last5/20`, `lastonly10/30`) | Cross when the far queue is < 1.5× own size or ≤ N lots | size_k1.5 worse in every contract; wave1: last5 0.0, last20 0.1, lastonly10 1.1, lastonly30 1.5% | — | failed | B0_REPLAY, wave1/summary.txt |
| Tighter stops on B0 (2, 3 tick) | — | B0's own stop fires on 0.01% of UB orders and never elsewhere; a 3-tick stop on 0-0.2%; a 2-tick stop on 0.3-0.9%, which slightly raises cost | — | failed | B0_REPLAY |
| Own size left out of the imbalance (`exclown`) | — | B0_REPLAY: "no material difference"; wave1 -1.3%; VERIFY_CODEX: changes nothing; STRATEGY at 50k: +0.0039 [+0.0009, +0.0072] (central, dearer), -0.0043 [-0.0066, -0.0019] (kind) | — | not a handicap of B0 | B0_REPLAY, VERIFY_CODEX §3, STRATEGY §8 |

**B. Wave 1 / 1b / race model / aggregate (12-12; simulator before the slice-overfill fix; mean % cut vs B0 over six sizes)**

| Approach | What it is | Development-day result | Test | Status | File(s) |
|---|---|---|---|---|---|
| Depletion-race rules (`race20`, `raceonly20/50`) | Cross when far queue ≤ k × expected volume traded in one latency | race20 -0.3, raceonly20 0.8, raceonly50 1.6 | — | failed | IMPROVEMENT_TESTS, wave1/summary.txt |
| Race-model filter (`and05/10/20/35`, `only80/90`, `or70/85`) | Fitted race probability combined with B0's trigger (names only; definitions not in the markdown) | and05 4.0, and10 5.0, and20 5.6, and35 4.8; only90 -146.1, or85 -157.2, or70 -239.0, only80 -431.3 | — | failed | race/summary.txt |
| Protect a near-front order (`hold20`, `hold100`) | No cross while ≤ 20 / 100 lots are ahead | 0.2 / -0.0 | — | failed | wave1/summary.txt |
| `partial_keep` | Keep the resting order while the IOC is out | -0.2; re-run after fixes +0.0001 tick at 1k ("worth nothing") | — | failed | wave1, VERIFY_CODEX §4.6 |
| `limit_far` (part of "repaired B0") | Cross with a limit; remainder rests at the far price | -1.2; re-run +0.0020 at 1k (5% of B0 cost, 0.0012-0.0029), -0.0094 at 50k; R0 -0.011 / -0.034 at 25k / 50k; STRATEGY: "repaired B0" dearer than B0 (+0.0096 at 50k) | — | small-size gain only; not adopted | wave1, VERIFY_CODEX §4.6, STRATEGY §9 |
| `fast_rejoin` | Re-join without waiting for the IOC reply | 1.4; re-run +0.0011 at 1k (3%) | — | not adopted | wave1, VERIFY_CODEX §4.6 |
| `combo_lf_pk_th5` | θ+0.05 + limit_far + partial_keep | 4.0 | — | dropped | wave1 |
| Slicing (slice05/10/15/25, `_never`, `_th3`, `_fast`, `_lf`, `andNN_slice10`) | Show 5-25% of the touch and refill | slice10 15.6, slice25 12.4; slice10_never 33.1, slice05_th3_fast 25.9, slice10_th3 23.4, slice05 18.2; and20_slice10 32.3 | — | invalid (slice overfill bug, fixed in 1f3feeb); also rejected: "fails the absorb stress; fat tails" (STRESS_absorb_slice10_never, UB 1k: -45.6%) | CLAUDE.md, wave1b/race summaries, PREREG_FINAL, final_dev_report.csv |
| Cross-validated aggregate | Best rule per cell, chosen by cross-validation | 32% (before the fix) | — | withdrawn; after the fix the surviving combination was B1 itself | CLAUDE.md, BEYOND_B1 §1, aggregate/cv_best_rule.csv |

**C. Placement, back-off and optimal control (12-12)**

| Approach | What it is | Development-day result | Test | Status | File(s) |
|---|---|---|---|---|---|
| Back-off (owner's idea) | Step one tick behind when own share ≤ φ; return on recovery to φ+0.2, after 1 s, or when the price moves up | Cut vs B0 (UB/ZB/ZF/ZN/ZT): B1 21.7/30.2/16.6/28.9/49.0; φ0.1 2.5/8.4/-13.5/-35.5/25.3; φ0.1 hold 1.9/-8.2/-9.9/-34.6/36.4; φ0.2 -10.6/-8.8/-24.5/-68.6/17.6; φ0.2 hold -10.3/-28.3/-32.6/-76.8/50.0; φ0.3 -17.5/-20.6/-34.4/-76.1/13.1; B0 + back-off -18.2/-37.9/-23.1/-54.5/-38.2. Median fill 16→61 s; p95 0.77→1.63 | — | failed | BACKOFF |
| Rest behind / ladders / learned placement | — | "not robust across day folds" | — | failed | PREREG_FINAL; wave8/report.csv, placement/ |
| Holds and rescue crosses (12-12 version) | — | "no gain" | — | failed | PREREG_FINAL; placement2/report.csv |
| Next-move models (16 top-of-book features) | — | "no information beyond imbalance" | — | failed | PREREG_FINAL, VERIFY_CODEX §4.7 |
| Stochastic control (Fable, quasi-variational inequality, six switches) | Rest, chase/hold, take, improve, rest behind/pull, shown size | Take, hold and crossing the deep part worse than B1 in every bucket; improving inside a wide spread worth at most 0.003 tick; ceiling ~26% (23-30%) FIFO, 45-53% ZT | — | "B1 is the optimum" superseded | OPTIMAL, math/fable_optimal.md |
| Codex control model | — | Agrees for one-tick markets; 30-40% as an ambitious target | — | — | OPTIMAL, math/codex_optimal.md |
| Dynamic programme (18,144 states, ZN/ZF) | Value iteration and one policy-improvement step | Changed 0-13 states. Cut vs B0: B1 21.9% (t 3.0); mdp 20.4% (-1.9% vs B1, t -2.3); mdppi 21.3% (-0.8%, t -1.4); mdppic (ZF) 16.2% (-0.2%) | — | did not beat B1 | mdp/REPORT.md, OPTIMAL |
| Regime conditioning and cross-contract lead (Opus) | 60 regime rules; lead-lag | None of 60 beat B1 leave-one-day-out; leads add ≤ 0.004 AUC at 1 ms | — | failed | OPTIMAL, math/conditioning.md |
| ZT: rest behind ≤ 30 s if the last mid move was < 1 s before arrival | — | ZT 39% → 47%, picked from ~75 variants; ZT study final `zt_rba1s` +0.040 [-0.31, +0.35] / +0.122 [-0.21, +0.41] | — | failed | OPTIMAL, beat_b1/zt_prorata.md, trials.csv |

**D. B1 and the 12-13 verification round**

| Approach | What it is | Development-day result | Test / registered | Status | File(s) |
|---|---|---|---|---|---|
| B1 (`wide_never`) | Never cross on imbalance; one tick inside when spread ≥ 2 ticks; B0's re-join and stop | Primary 22.6% (14.8-30.3), ZT 45.3%. By size 32/28/23/20/18/14%; t UB 3.2, ZB 3.1, ZF 2.4, ZN 2.4, ZT 6.1. Worlds (FIFO, ratio of means): R0 26.3/17.5/8.2/-1.9/-12.0/-21.9; RK 30.6/25.6/20.1/13.9/7.3/-4.5; full 30.9/26.2/21.9/18.4/15.8/11.2. Exchange clock, 1k RK: 0.0361 vs B0 0.0461, +0.0100 [+0.0072, +0.0130], 17/17 days | 20.4% [9.1, 29.4]; erratum 19.2% [7.0, 28.3]; exchange-clock H3 +0.0087 [+0.0063, +0.0110], 13/13, PASS | adopted: reference for small patient orders (grade A); core of B2 | PREREG_FINAL, TEST_RESULT, CALIBRATED, BEYOND_B1 |
| `touch_never` | Never cross, no step inside | Calibrated 24.2/19.8/15.5/10.5/4.1/-6.2 | in the 12-12 test set; not reported | not adopted | CALIBRATED, PREREG_FINAL |
| Step one tick inside a wide spread | Part of B1 | Receive clock: about 20% of B1's edge (dropping the cross is 80%); without it B1's saving falls by 0.0035. Exchange clock: removing it from B1 +0.0001, adding it to B0 -0.0003 | `noimp` +0.0006 [-0.0002, +0.0014], 5/13 days | kept in B1/B2; worth ~0 on the exchange clock | TIME_LEFT §5, VERIFY_CODEX §4.5, BEYOND_B1 §3, §10 |
| B1 then B0 after 60 s (`sw60`) | — | 27.9/22.2/17.4/11.5/2.8/-6.4 | — | not adopted | CALIBRATED §3 |
| B0 + step inside when wide | — | 5.0/3.9/3.3/2.5/1.5/0.2 | — | not adopted | CALIBRATED §3 |
| Informed-parent re-weighting | Side agrees with the next-minute move with probability q | B1 cut by q: 0.50 32/28/23/20/18/14; 0.55 19/16/14/12/11/10; 0.60 12/10/8/7/7/6; 0.70 5/3/2/2/2/1; 0.80 1/-1/-2/-2/-1/-2. Crossover: "75-80%" (VERIFY), corrected to 77-82% at 1k-2.5k full/central and 67-69% at 2.5k no-advance/R0. Exchange clock: B0-B1 +0.0024 [-0.0008, +0.0057] at q 0.70, -0.0015 at 0.80. 50k: B2 cheaper than B0 while q is below about 2/3 as replayed, about 60% conserved | — | open (desk's q unknown); B2 sends informed large parents to B0 | VERIFY §4, VERIFY_CODEX §4.7, BEYOND_B1 §6, STRATEGY §4.3, §5.6 |
| Desk arrival-mix re-weighting | Book leaning against the order at arrival (I mostly 0-0.7) | B0 1k 0.036 → 0.070 tick. B1 cut: full 23/20/17/15/13/10, half 23/20/16/12/7/2, none 20/12/4/-6/-19/-33. Recomputed: full 23.1/19.4/15.8/14.4/13.5/10.8; RK 22.7/18.8/14.1/11.0/5.5/-6.5; R0 19.9/12.0/3.5/-5.2/-16.8/-30.8; no add credit 18.5/10.2/1.0/-7.7/-19.2/-33.1 | dev + test pooled (30 sessions), re-weighted only | descriptive | VERIFY §7, VERIFY_CODEX §4.7 |
| Repaired B0 (limit cross, fast re-join, keep resting) | — | +0.0020 / +0.0011 / +0.0001 at 1k; "gains only 3-5%" | — | not adopted | VERIFY_CODEX §4.6, CLAUDE.md |
| Cost anatomy / endgame (trailing stop, early finish) | — | Trailing stop -0.016 mbp [-0.041, +0.001]; early completion with hindsight ≤ 0.0002-0.006 tick on ZN | — | failed | FOLLOW §1, beat_b1/cost_anatomy.md |
| ZT pro-rata rule | Rest one tick behind after an adverse move | +0.12 mbp [-0.21, +0.41] | — | failed (the K matching model was merged) | FOLLOW §1, beat_b1/zt_prorata.md |
| L3 signals | 43 order-level features; volume-clock cross | +0.004 mbp [-0.006, +0.018]; L3 adds at most 0.001-0.003 AUC | — | failed | FOLLOW §1, beat_b1/l3_signals.md |
| Cross-market signals | Cross on a burst in the other contracts | +0.09 mbp [-0.06, +0.26]; a placebo with the feed delayed 1 s keeps the saving | — | failed | FOLLOW §1, beat_b1/cross_market.md |
| Follow step (`follow_t`, `B0_follow`; variants f0/f50/f200/f1000/f5000, a50/a200, share triggers) | After 200 ms alone at a better price than every other order on its side, re-join the real touch | Study: +4.16 mbp [+3.73, +4.59] vs B1 (PASS); its first choice `follow` FAILED the tail. Claude's re-run vs B1: full +0.50, no advance +0.54, RK +3.87 [+3.47, +4.28], R0 +16.2, ADV -0.24 [-0.60, +0.09]; scorecard FAIL (p95 +8 to +17% in 5 of 24 cells). B0+follow vs B0: +0.13 / +0.19 / +2.06 / +9.06 / +3.71. ADV wait 50 ms +0.68 [+0.24, +1.12]; 1 s -1.13 | 3rd look: H1 PASS, H2 PASS (section 2) | withdrawn as a live recommendation; STRATEGY uses it only to size the stranded-order handicap (B0+follow -17%, B1+follow 21% conserved) | FOLLOW, PREREG_FOLLOW, VERIFY_CODEX §4.4, STRATEGY §8, beat_b1/large_orders.md |
| Real lone-order fate (no simulator) | 815,000 episodes; 171,000 remnants | Remnant alone median 0.09-0.12 ms; alone and unfilled after 200 ms 0.0% (ZT 0.3%); larger remnants joined 62-70% | — | evidence against the follow step's state occurring live | FOLLOW §4 |

**E. Deadlines and crossing by time left (12-13, receive clock unless marked)**

| Approach | What it is | Development-day result | Test / registered | Status | File(s) |
|---|---|---|---|---|---|
| B0 vs B1 by time allowed | Deadline sweep | B0 minus B1 at 1k RK: -0.0192 (10 s), -0.0084 (30 s), +0.0011 (60 s), +0.0081 (120 s), +0.0108 (300 s), +0.0115 (30 min). Exchange clock, B1 minus B0: +0.0192, +0.0098, +0.0010, -0.0062 (2 min), -0.0096 (5 min), -0.0100 (30 min) | — | finding: ranking reverses below about 1 minute | VERIFY_CODEX §4.2, CONCLUSIONS C10, STRATEGY §4 |
| B1, then B0's cross after 25% of the time | — | Vs the better fixed rule: -0.0001 (30 s), +0.0041 [+0.0009, +0.0081] (60 s), +0.0011 (120 s), -0.0003 (300 s); beats B0 by 0.0051 [0.0010, 0.0092] at 60 s; 50% and 75% hand-overs worse | unregistered | superseded by the staged rule | VERIFY_CODEX §6 |
| Crossing by time left (`c20_45`; variant `c20_45_5`) | No cross while > 45 s left; B0's threshold from 45 s; −0.1 from 20 s (variant: −0.2 in the last 5 s) | Vs the better fixed rule, mean of 8 deadlines, 1k/2.5k/5k: RK +0.0038/+0.0041/+0.0045, R0 +0.0040/+0.0044/+0.0044; not worse in 48 of 48 cells; half-sample +0.0038; third stage +0.0005 [+0.0004, +0.0008]. 2-30 min vs B0 +0.0096 [+0.0051, +0.0144] (R0 +0.0071); 5-30 min vs B1 -0.0000; ≤ 1 min vs B0 +0.0056, vs B1 +0.0113. Exchange clock (B2, small): minus the cheaper of B0/B1 -0.0097 (10 s), -0.0067 (30 s), -0.0054 (60 s), -0.0014 (2 min), -0.0001 (5 min), 0 (30 min) | registered (PREREG_TIME_LEFT, H1-H3 plus H1m-H3m), not read | in B2 (grade B: registered, not read) | TIME_LEFT, PREREG_TIME_LEFT, STRATEGY §4 |
| NX / why_b1 decomposition | B0 without the imbalance cross | Of 4,738 crosses: one-tick move 88.1% (same price 99.8%), never moved 6.4%, ran 2+ ticks 5.5% (cross cheaper in 75%). Cross costs 0.0092 [0.0040, 0.0144]; B0 0.0388, NX 0.0296, B1 0.0273. Exchange clock: 85.9% / 7.7% / 6.4% | — | descriptive | TIME_LEFT §5, BEYOND_B1 §9 |
| Hindsight cheaper-of-two ceiling | — | 0.0103 tick, i.e. 0.017 below B1 (receive clock); later ceilings +0.0164 / +0.0173 | — | bound | TIME_LEFT §5, BEYOND_B1 §4 |

**F. Beyond B1 (12-14, exchange clock, 1k RK, 30 min, 56,576 paired orders)**

| Approach | What it is | Development-day result | Test (13 days) | Status | File(s) |
|---|---|---|---|---|---|
| Selective crossing, 20 causal features | Trees and ridge, out of fold by day | Cross always -0.0102; hindsight ceiling +0.0164; fitted rule -0.0002 [-0.0008, +0.0002] | — | failed | BEYOND_B1 §4 |
| Selective crossing with the order's queue place | — | Cross always -0.0097 [-0.0128, -0.0069]; ceiling +0.0173; fitted rule -0.0001 [-0.0004, +0.0002]; cross loses in every place × lean cell (-0.007 to -0.032) | — | failed (the script's depth features use a whole-session median, a look-ahead; the verdict stands) | BEYOND_B1 §4, §9; EXECUTION_IMPROVEMENT §8 |
| Stay away from the touch 30 / 120 s after an adverse move | — | +0.0008, +0.0009 | — | failed | BEYOND_B1 §4 |
| Rest one tick behind when the book leans | — | +0.0019 [+0.0010, +0.0027] | — | failed | BEYOND_B1 §4 |
| Join only short queues | — | +0.0018, +0.0026 | — | failed | BEYOND_B1 §4 |
| Pull orders around 08:30/10:00/13:00/14:00 NY | — | 2.6% of B1's bad tail; at most 0.001 | — | too small to measure; not tested as a rule | BEYOND_B1 §4, STRATEGY §6.4 |
| Fresh level (`fresh300`) | Do not join the arrival queue; wait for a newly formed level | Receive clock: -0.0137 [-0.0179, -0.0091] (R0 -0.0146, full -0.0135, 2.5k -0.0116, 5k -0.0095 RK / -0.0119 R0); at 5 ms -0.0030 [-0.0070, +0.0011]. Exchange clock: -0.0046 [-0.0087, -0.0003], family p 0.49; placebo +0.0012; at 20 ms +0.0033 (n.s.). Prereg config -0.0047 [-0.0089, -0.0004]; STRATEGY "nothing at 5k"; handoff 0.03149 (31.8% vs B0) | reported, not a hypothesis: -0.0069 [-0.0111, -0.0028], 10/13 | lead for new data only | CLAUDE.md, BEYOND_B1 §3, §10, STRATEGY §4, EXECUTION_IMPROVEMENT |
| Hold at the front (H1, `hyst180q25s0`) | One tick away: keep place ≤ 180 s while lots ahead ≤ 25% of the day's mean touch | -0.0065 [-0.0091, -0.0042], 16/17 days; receive clock -0.0056; ≥ 2 ticks worse 1.35% vs B1 0.42% | -0.0023 [-0.0049, +0.0008], 10/13, p 0.17 (Holm 0.34): FAIL | failed; not recommended | BEYOND_B1, PREREG_HOLD |
| Hold at the front after 50 ms (H2, `hyst180q25`) | Same, with a 50 ms unconditional hold first | -0.0119 [-0.0154, -0.0083] (BEYOND, exact wake-ups); -0.0114 [-0.0151, -0.0077] (PREREG_HOLD, event-driven timers); receive clock -0.0014 [-0.0062, +0.0036] | -0.0020 [-0.0057, +0.0020], 8/13: FAIL; receive clock +0.0094 (worse on 13/13) | failed | BEYOND_B1, PREREG_HOLD |
| 50 ms wait alone (`hyst005`) | — | -0.0056 [-0.0086, -0.0024]; receive clock +0.0058 [+0.0015, +0.0106] | +0.0013 [-0.0012, +0.0038], 4/13 | "dead" | BEYOND_B1 §5, §10 |
| Hold whatever the place (`hyst180`) | — | -0.0119 [-0.0204, -0.0036]; 24.2% of orders ≥ 1 tick worse | +0.0131 [+0.0006, +0.0272], 3/13 | failed | BEYOND_B1 §5, §10 |
| Front 40% (`hyst180q40s0`, `hyst180q40`) | — | -0.0072 [-0.0103, -0.0044]; -0.0129 [-0.0168, -0.0090] | -0.0041 [-0.0068, -0.0010]; -0.0021 [-0.0062, +0.0025] | 40% front: lead for new data only | BEYOND_B1 §10, §12 |
| Hold in ZN/ZF only | — | ZN -0.0035, ZF -0.0099 | ZN -0.0053, ZF -0.0104 (UB +0.0078 reversed) | lead for new data only | BEYOND_B1 §10 |
| Give the hold up when the imbalance turns (60/75/90%); hold once/twice | — | -0.0108 / -0.0117 / -0.0118 vs -0.0114; -0.0113 / -0.0114 | — | no gain | BEYOND_B1 §4 |
| B0 + hold | — | +0.0012 worse than B0 | — | failed | BEYOND_B1 §4 |

**G. GPT-6.3 Astra handoff (12-14; development days only; percentages vs B0 unless stated)**

| Approach | What it is | Development-day result | Test | Status | File(s) |
|---|---|---|---|---|---|
| Balanced / Split entry routing | One choice at arrival among B1, Fresh, H1 by own share | 1k, 30 min, 17 days: B0 0.04614, B1 0.03616 (21.6%), Fresh 0.03149 (31.8%), Balanced 0.03208 (30.5%), Split 0.02945 (36.2%). Vs B1: Balanced 0.00408 [0.00137, 0.00678], Split 0.00671 [0.00422, 0.00918] | — | exploratory; Split routes to the failed H1 | EXECUTION_IMPROVEMENT §2 |
| Hold with 50 ms grace and 40% front | — | 0.02327, 49.6%, with 2.091% of orders ≥ 2 ticks worse | test-implied ~25% | "never a confirmed half-cost strategy" | EXECUTION_IMPROVEMENT §2 |
| Three-band exact minimisation | B0/B1/Fresh/H1 chosen by imbalance band | 41.2% in sample (44.5% with per-contract cutoffs); walk-forward 32.1% / 28.1% on the last 12 days; 2.5k / 5k 26.4 / 24.4% | — | exploratory | EXECUTION_IMPROVEMENT §2 |
| Learned forecasts → action choice (logistic, boosted, MLP, attention) | 34 causal features; forward blocks | 12 days: boosted → ridge 0.02930 (34.8%), 0.911% ≥ 2 ticks; restricted logistic B1/Fresh 0.03117 (30.7%), 0.401%, vs B1 0.00502 [0.00056, 0.00918], vs Fresh 0.00085 [-0.00095, +0.00260]. Missed the 50% line of 0.02248 | — | exploratory; does not beat always-Fresh (+0.0009, interval through zero) | EXECUTION_IMPROVEMENT §3, §8 |
| Forecast models (AUC/Brier) | — | Next / 3rd / 5th change AUC .758 / .725 / .703 with imbalance alone; attention 10 s Brier gain 0.00300 [0.00228, 0.00376]; event-direction gains 0.00010-0.00027 (intervals cross zero) | — | negligible for direction | EXECUTION_IMPROVEMENT §3 |
| 50k display caps (audited) | Measured against a full-display passive control, not B0 | RK: 10k cap 47.4%, 5k 48.1%; price stress -42.3% / -80.7%; prints 59.0% / 62.5% | — | superseded by STRATEGY's clips with a B0 control | EXECUTION_IMPROVEMENT §4 |
| Learned choice of cap | — | Ridge 49.8% vs full; vs 10k cap .00542 [-.00106, +.01201]; stressed -59.7%; stress-weighted trees 36.3% | — | "fragile" | EXECUTION_IMPROVEMENT §4 |

**H. Complete strategy B2 (12-14; 17 development days, exchange clock, ticks per lot)**

| Approach | What it is | Development-day result | Test / registered | Status | File(s) |
|---|---|---|---|---|---|
| B2 | B1 + time-left cross (−0.2 from 5 s, sweep at the deadline); above 7.5k with ≥ 5 min: 5k clips with a pace; above 7.5k with 45 s-5 min: B0; desk stop | Central world, 30 min, as replayed: 1k 21%, 5k 15%, 10k 28%, 25k 49%, 50k 63%. Volume conserved: 10k 10%, 25k 24%, 50k 38% (5 min: 8 / 18 / 25%). 50k conserved by world: kind 48, central 38, harsh 5, prints -4% (n.s.); harsh 10k -15%, 25k -8% (dearer). Half-cost G at 50k: -0.0185 [-0.0235, -0.0141] as replayed, +0.0176 conserved | registered (PREREG_STRATEGY: B2v-B0 dev 50k -0.0536 [-0.0591, -0.0485], 25k -0.0228 [-0.0273, -0.0180], 10k -0.0067 [-0.0101, -0.0031]), not read | delivered; small patient part grade A, time-left grade B, large-order part grade C | STRATEGY, PREREG_STRATEGY |
| Clip-size ladder | Show 20k / 10k / 5k / 2.5k / 1k at a time | 50k: B0 0.1422, B1 0.1503, 20k 0.0861, 10k 0.0653, 5k 0.0526, 2.5k 0.0485. 25k: B0 0.0959, B1 0.0912, 20k 0.0761, 10k 0.0593, 5k 0.0492, 2.5k 0.0437. 10k: B0 0.0657, B1 0.0581, 5k 0.0475, 2.5k 0.0411, 1k 0.0359. Conserved central (hold form): 2.5k 48%, 5k 38%, 10k 20%, 20k 2% | — | 5k chosen for tail and time | STRATEGY §5.1-5.2 |
| 2.5k clips | — | One extra 0.014 per lot at 50k conserved; ≥ 2 ticks 4.8% vs 2.9%; 283 s vs 182 s | — | not adopted | STRATEGY §5.2 |
| Clip sized to the contract's touch (5% of median touch) | — | -0.0045 [-0.0069, -0.0022] vs 5k clip; tail 3.9% vs 2.7%; +55 s | — | lead, not in B2 | STRATEGY §5.1 |
| Level-following clips (3/5/10% of touch; Q50, Q100, adaptive) | — | dearer than B0; showed one lot at empty prices | — | withdrawn as evidence | STRATEGY §5.1, §8 |
| Clips spaced 5-20 s apart | — | 5k +0.0058 (5 s); 10k +0.0049 (20 s); 2-3× the tail | — | failed | STRATEGY §5.1 |
| Wait 50 / 500 ms before the next clip | — | dearer than 5 ms | — | failed | STRATEGY §5.4 |
| B2w (5 ms wait before the next clip) | — | 50k central 0.0472 / 0.0825 conserved, vs B2 0.0526 / 0.0887; harsh conserved +0.0161 (5 min), +0.0162 (30 min) | registered as secondary, reported only | not in B2 | STRATEGY §5.3, PREREG_STRATEGY |
| B0C (B0 with a 10k display cap) | — | As replayed 25% at 50k central. Conserved (hold), kind/central/harsh: 50k 30 min 4 / 7 / 5%; 2 min -4 / -5 / -12%; 5 min 2 / 4 / 0%; 25k 30 min 1 / -3 / -4% | reported only | not recommended | STRATEGY §5.7 |
| Pace | Done by 80% of the time, 20 s turns (best of 9 settings) | 50k with 5 min: clip alone 0.0821 (15% swept), + time-left cross 0.0757 (9%), + pace 0.0701 (7%) | — | part of B2 | STRATEGY §5.4 |
| Clips with 45 s-5 min | — | As replayed 2-24% (50k: 5% at 1 min, 24% at 2 min). Conserved, 2 min, central: 10k -0.0009, 25k -0.0020, 50k +0.0006; harsh 50k +0.0630 | — | B0 used there instead | STRATEGY §5.3 |
| Clips at ≤ 45 s | — | 50k, 30 s: 0.2765 vs whole order 0.2725 | — | not used | STRATEGY §5.4 |
| Taker fills removed (`no_take_join`) | Check that clips' gain is not marketable-child fills | 5k clip 0.0455 vs 0.0526 (30 min); 0.0922 vs 0.0821 (5 min) | — | check | STRATEGY §5.1, §8 |
| Size-dependent split | Whole order with the time-left cross at 1-5 min | 10k 0.0806 vs B0 0.0860; 25k 0.1158 vs 0.1177; dearer at 50k; worth at most 0.005 | — | not adopted | STRATEGY §5.3 |
| Reactions to adverse moves, small orders | Rescue cross, B0 cross after a move, tighter stops | Rescue cross after 1st move +0.0815 [+0.0772, +0.0862], 2nd +0.0014, 3rd +0.0000; B0 cross from 1st move +0.0003; stops at 1/2/3/5 ticks +0.0376 / +0.0036 / +0.0004 / +0.0001 | — | failed | STRATEGY §4.1 |
| Reactions to adverse moves, large (10k clip of a 50k parent) | — | Show everything + B0 cross from 1st move +0.0210 [+0.0176, +0.0246], 2nd +0.0033, 3rd +0.0002; show everything from 2nd, never cross +0.0031; rescue after 2nd +0.0067, 3rd +0.0000; stops 2/3/5 +0.0313 / +0.0103 / +0.0038 (25k: +0.0129 / +0.0040 / +0.0016) | — | failed | STRATEGY §5.5 |
| Routing by market state (walk-forward `route`) | — | Equals the best fixed rule; no state reverses the ranking | — | failed | STRATEGY §4.2, §5.3 |
| ZT under B2 | K-matching replay | Cut vs B0: 1k -2% (30 s), 21% (1 min), 42% (2 min), 55% (5 min), 57% (30 min); 10k -1% (n.s.) / 48% / 52%; 50k 5% / 51% / 66%. ZT 10k at 1-2 min: B1 cheaper by 0.0054 (n.s.) and 0.0275 [0.0199, 0.0346] | — | ZT ≤ 30 s → B0; "ZT 10k with 1-5 min → B1" not coded | STRATEGY §6.2 |
| Real-order markouts (no simulator) | Shown size vs icebergs vs reload chains | Shown whole, 50k+: -0.091 [-0.209, +0.019]. Icebergs at 25-50k +0.066 [+0.007, +0.135] vs shown -0.013; at 50k+ hidden +0.092 vs shown -0.089 [-0.177, -0.003]. Reload chains +0.110 to +0.197 below 25k | — | grade D (not causal) | STRATEGY §7 |

**I. Proposed, not tested (status: open)**

- Netting opposite parents (Fable: netting about 35% of orders gives 50%).
- Pre-positioned queue priority.
- Speed in tens of microseconds.
- Display-impact event study (a first study prices 15-50% of a large displayed add).
- Start-time choice or delayed start.
- Ladders, roll calendars, intercommodity spreads.
- Iceberg and implied-order handling in the signal.
- Event and time-of-day rules (08:00-09:00 costs about twice the rest of the day).
- Separate order and cancel latency.
- DeepLOB, TLOB, GRU or Mamba models; reinforcement learning; fill-hazard and survival models; an adaptive large-order schedule.
- The desk's own split test.

Sources: OPTIMAL, BRAINSTORM, IMPROVEMENT_TESTS, VERIFY_CODEX §6, EXECUTION_IMPROVEMENT §5-6, LIVE_AB_PLAN.

## 2. Test reads

The 13 test days are 2026-11-23..12-11, excluding 11-26 and 11-27.

| # | Date | What was registered | Outcome | File |
|---|---|---|---|---|
| 1 | 2026-12-12 | PREREG_FINAL (commit 6ab3b11): B1 vs B0. Seed 3, 1 ms, FIFO 4×6 cells, equal weight; claims "beats" (lower bound > 0), "halves" (point ≥ 50%) | **PASS (beats):** 20.4% [9.1, 29.4]; all 24 FIFO cells positive. **"Halves" FAIL.** ZT 49.7% [38.6, 60.8]; DV01-weighted 15.0%. Latency 0.5 ms 17.9% (4.2-28.5), 2 ms 19.5% (9.5-27.9). Stress twins: no advance 11.7%, half fill 14.7%, half crossing-add 16.7%, no crossing-add -0.2%. p95 up in UB (0.72 vs 0.50), ZF (0.97), ZT (1.18); 65,520 orders per policy | TEST_RESULT, PREREG_FINAL |
| 2 | 2026-12-13 | Erratum: same frozen comparison re-run after commit 8b5adef (no rule changed) | 19.2% [7.0, 28.3]; ZT 48.7% [37.3, 59.9]; no crossing-add -2.2%; half 15.3%. By size: full 30.9/25.1/19.6/15.9/12.8/11.0; half 30.2/23.3/17.1/11.6/5.8/3.6; none 22.2/11.9/2.4/-6.4/-17.0/-26.5 | TEST_RESULT (erratum) |
| 3 | 2026-12-13 | PREREG_FOLLOW (3rd look): H1 B0+follow vs B0; H2 B1+follow vs B1; H3 expected; 5 worlds | **H1 PASS:** +0.12 [+0.06, +0.20] full, +0.16 [+0.08, +0.25] no advance, +1.88 [+1.50, +2.36] RK, +8.85 [+7.73, +10.10] R0, +4.00 [+2.99, +5.30] ADV. **H2 PASS:** +0.60 [+0.21, +1.19], +0.65 [+0.25, +1.22], +4.01 [+2.81, +5.65], R0 +17.1 [+13.9, +21.3], ADV +0.18 [-0.88, +1.73]. **H3** holds at 1k-10k (worse by 0.6-1.5 mbp), not at 25k (-0.01 [-1.86, +2.64]), better at 50k (+5.3). Secondary: B1 vs B0, R0 test 23.1/11.6/0.6/-6.7/-15.3/-24.9. Later: "never worse" false by size; step no longer recommended | FOLLOW §5, PREREG_FOLLOW, VERIFY_CODEX §4.4 |
| — | 12-13 | Not reads: stored test results re-aggregated (desk arrival mix, informed orders, VERIFY_CODEX §4.1/§4.4/§4.7). B0's cost and the look-ahead bound had been computed on all sessions about 4 h before B1 was registered | disclosed | VERIFY_CODEX §4.7, CONCLUSIONS B3 |
| 4 | 2026-12-14, 03:46-04:10 | PREREG_HOLD (dff5975, 4th look): exchange clock, exact wake-ups, aggressor fills skipped. Primary cell RK 1k, 43,264 orders; H1 / H2 (Holm), H3 | **H1 FAIL:** -0.0023 [-0.0049, +0.0008], 10/13, p 0.17 (Holm 0.34). **H2 FAIL:** -0.0020 [-0.0057, +0.0020], 8/13, p 0.36 (0.36). **H3 PASS:** +0.0087 [+0.0063, +0.0110], 13/13, p 0.0002. B1 0.0336, B0 0.0422. Secondary H1: R0 -0.0036 [-0.0064, -0.0003] (p 0.048 / 0.097 Holm: still fail); 2.5k -0.0025; 5k -0.0022; receive clock -0.0026, and H2 +0.0094. By contract H1: ZN -0.0053, ZF -0.0104, ZB -0.0011, UB +0.0078. FOMC days H1 +0.0017 vs -0.0030. ≥ 2 ticks: B1 0.36%, H1 1.30%, H2 1.75%, B0 0.22% | BEYOND_B1 §10, PREREG_HOLD, `runs/prereg_hold_test/RESULT.txt` *(root)* |
| 5 | registered 2026-12-13, not read | PREREG_TIME_LEFT (receive clock): H1 candidate vs B0 at 2-30 min (dev +0.0096 [+0.0051, +0.0144]); H2 candidate vs B1 at 5-30 min (dev -0.0000 [-0.0001, +0.0000]); H3 vs both at 30-60 s (dev +0.0056 [+0.0036, +0.0075] / +0.0113 [+0.0071, +0.0158]). Amendment 1: 12-14 becomes a look day; 17 sessions; adds a tick-arrival read (H1m-H3m) | pending; first pull 12-14 had 0 of the sessions | PREREG_TIME_LEFT, DATA_QUOTE |
| 6 | registered 2026-12-14, not read | PREREG_STRATEGY: B2v - B0, central, 30 min; H1 50k (MME -0.015), H2 25k (-0.0075), H3 10k (-0.0025); Holm. Amendment 1: 17 sessions and a tick read (H1m-H3m); confirmed only if it passes in both reads | pending | PREREG_STRATEGY, DATA_QUOTE |
| — | planned, desk-run | Live A/B, design A (split parents): 4,000 FIFO pairs (power 98% / 87%), 1,000 ZT pairs. 50k split test: about 1,200 parents per arm (replay saving), about 3,500 (conserved), about 12,600 at 25k | not run | LIVE_AB_PLAN, STRATEGY §11 |

## 3. Simulator and data facts

**Data**
- CME Globex MBO (Databento `GLBX.MDP3`): 8 roots (ZT, Z3N, ZF, ZN, TN, TWE, ZB, UB), front and second contract, read-only in the ust-alpha data folder.
  - PLAN: 2026-10-29..12-04, "32 files, 17 GB, about 29 million events a day".
  - Later: extended to 12-11 (CLAUDE.md: "MBO 32 weekdays"; BRAINSTORM: "32 sessions (2026-10-29 to 12-11)").
  - Held files are 0.48-0.81 GB per session compressed; billable 1.38-2.35 GB (DATA_QUOTE).
- bbo-1s and tbbo: 2025-11-30..2026-12-04 (PLAN).
- Replays use the most active contract of ZT, ZF, ZN, ZB, UB; ZT is reported apart.
- Development: 17 sessions, 2026-10-29..11-20 (PLAN writes "..11-21"). Test: 13 sessions, 2026-11-23..12-11 (PLAN had fixed 11-23..12-04).
- Fresh sessions: 2026-12-15..2027-01-15 without 12-24..01-01, 17 sessions after Amendment 1 (CLAUDE.md, written earlier at 17:33, still says 18). Pulled weekly at USD 0; `runs/fresh_days.txt` is not written until all sessions are in.
- DV01 per contract: ZT 36.2, ZF 41.0, ZN 61.6, ZB 127.7, UB 162.2 (UB uncertain: 195-235).
  - 1k = 16 ZN / 24 ZF / 8 ZB / 6 UB lots.
  - 50k = 812 / 1,220 / 392 / 308 lots, which is 48% / 133% / 67% / 72% of the median touch.
- Ticks: ZT, Z3N 1/256; ZF 1/128; ZN, TN 1/64; TWE, ZB, UB 1/32.
- Arrivals: NY 08:00-15:00 regular hours, a buy and a sell at each instant.
  - 5-minute slots with ≤ 300 s jitter; seed 2 on development, seed 3 for the first test read.
  - One per minute: 56,576 development / 43,264 test orders.
  - Every 2 minutes with 2-minute jitter in STRATEGY: 28,288 per cell, ZT 7,072.
  - Amendment 1 adds arrivals "on ticks" (mid-changing events).
- Cost: before fees (the desk pays no fees).
  - Benchmark was the arrival mid until the owner set it on 12-12 to the arrival weighted mid (microprice); the mid stays secondary (`USTEXEC_BENCH=mid`).
  - The 30-minute horizon sweep is never reached.

**Fill rules and worlds**
- Base rules:
  - Conservative FIFO: join the back of the queue; advance when orders ahead fill or cancel (tracked by order id).
  - Fill only from real trades at our price (after the queue ahead) or through it, capped at print size.
  - Crossing orders take displayed size only; no hidden-size credit; no implied orders in the feed.
- Worlds differ only on the lone-quote case: our order alone at a price, and a real opposite order arrives there.
  - **full / kind:** every such arrival fills us.
  - **no advance:** full credit, but cancels ahead do not move us up.
  - **RK / central:** aggressor remainders fill us for certain (`resid_sure`); passive arrivals fill with probability κ(I) from `scripts/depletion_curve.py`, drawn once per parent and price (`Policy.lone_kappa`); fitted on the same 17 days.
  - **R0 / harsh:** aggressor remainders only.
  - **ADV:** a passive arrival fills us only if the next real mid change is against us (look-ahead in the fill model only). R0 equals ADV for a rule that stays.
  - **PR / prints only:** no lone-quote fills; a trade-through fills us only when no real order is ahead.
- Earlier stress twins: `noxadd` (no crossing-add credit), `XA50` (half), `h50` (half fill credit), `noadv`, and "absorb" (later described as a one-sided price stress).
- 12-14 stresses:
  - `Policy.conserve`: traded volume conserved; lag form = 1, hold form = 2.
  - `no_take_join`, half print, cancels do not advance, 5 ms latency, `debit_adds`.
  - No arrival credit at all; strict eligibility for arrival credits.
- ZT matching:
  - First approximated as 60% pro rata.
  - Then CME's K algorithm (TOP 100%, 40% FIFO, pro rata min 2, levelling, residual FIFO), which reproduces 95.4% of 468,958 real matches over 11 days. Without TOP 86.1%; without levelling 61.3%; pure FIFO 60.5%; ZF FIFO control 94.1%.

**Latency and clocks**
- Decisions use `ts_recv` plus 1 ms (primary). Also run:
  - 2 ms (ZN, 12-12); 0.5 and 2 ms (test read); 0.25 / 1 / 3 ms (Codex);
  - 0.1-20 ms sweep (12-14); 5 ms (STRATEGY).
- The owner gives the desk's latency as 0.5-1 ms; whether that is measured from the exchange event or from data receipt is unanswered.
- **Clock fix (12-14).** The queue had been ordered on the feed's receive clock, so orders the exchange accepted earlier but published later stood behind ours.
  - Feed gap: median 0.23-0.35 ms; 99th percentile 10-13 ms.
  - `sim.run(ts_event=...)` adds an exchange-clock option; the default is unchanged (19,968 orders compared).
  - Effect: B1 at 1k RK 0.0246 → 0.0361; B0 0.0364 → 0.0461; lots ahead of B1's re-join 107/48/42/32 → 374/127/105/68.
  - All earlier costs were too low: B1 by 32% (development) to 39% (test), B0 by 21-27%.
- The frozen configuration (hold read and STRATEGY) uses the exchange clock, timer, `wake_exact`, and `skip_aggr_fills`. The time-left registration stays on the receive clock.
- An order starts at the first exchange event after its arrival: median 91 ms later (CONCLUSIONS B10); 60 ms ZN/ZF, 120-140 ms ZB/UB (STRATEGY).
- A cross due inside a multi-record event acts after that event: 3.6% of B0's crosses; costs B0 about 0.001 tick.

**Main fixes, in order**
1. Wave 1: the far touch skips to the next level with liquidity (it had looped on an empty level; Fable flagged it).
2. **Slice overfill bug (1f3feeb):** all slicing results before it are invalid.
3. **8b5adef:** the liquidity ledger is kept per real order (it had been kept per price level), and the re-join is timed from the cross.
   - B1's cut at 10k 20.4 → 19.7%, 25k 17.6 → 16.8%, 50k 14.4 → 11.6%.
   - Test read 20.4 → 19.2%.
4. Calibration review:
   - `resid_sure`; one draw per parent and price.
   - Double use of a crossing offer debited (`Sim._take_order`).
   - ZT small prints carried in fractions; ZT costs +0.3 (B0) and +0.7 (B1) thousandths of a bp.
5. `Policy.timer`:
   - The deadline sweep had been 0.3-0.6 s late at the median, > 1 s for 24% of swept orders, up to 23 s.
   - Rules replayed together had woken each other.
   - Effect on B0-B1 ≤ 0.0001.
   - Stale worker processes wrote seven contract-days; these were deleted and replayed.
6. Exchange clock (above).
7. Hold-review checks:
   - `wake_exact`: -0.0119 vs -0.0114; 0.14% of orders differ.
   - `ack_decide`: 0 of 56,576 orders change.
   - `skip_aggr_fills`: 0.8% of fill records, 0.16-0.23% of lots, 0.0001.
   - Strict eligibility; `coalesce` (one decision per packet).
8. **`Sim._join` slice accounting (12-14, found in the Codex handoff):** every sliced result before 12-14 is superseded; 0 differing orders of 1,680.
9. STRATEGY review fixes:
   - Pace look-ahead (`Sim.act_t`): up to 4% of orders, ≤ 0.001 tick.
   - In-flight move after a full child fill: 0-1 order in 416.
   - Re-debit measured at 0.00-0.05% of lots.
   - Statistics fixes: `merged`, `verdict` p-value, unfinished orders counted, subset bootstrap, exact worst-5%, guard on the test days.
   - Cells relabelled (`playbook.py relabel`).
10. Known gap: in full / no-advance worlds a credited lone-quote lot stays in the book (0.00003 tick, in B0's favour).
11. Seen once, not changed: joins queued on the book of the next exchange event after their due time.

**Verification**
- Book rebuild matches Databento bbo-1s 100% (prices and sizes) on five contract-days (ZN ×2, ZF, ZT, UB); the pass mark was 99.9%.
- Codex audit found no double latency, no free queue priority for B1, and no aggressive/passive accounting asymmetry.
- Independent recomputation: largest difference 0.054 pp and 0.017 mbp.
- Fill reconciliation: 24 parents, 146 actions, 107 rests, and 2,258 fill records all reconcile to raw data. Of these, 1,470 are trades at our price, 37 takes, 18 aggressor remainders, and 733 lone-quote passive arrivals (1,121 lots for B0, 2,063 for B1). Not repeated by Claude.
- Notebook hooks give identical results on 30,240 orders.
- Feed check: 12 contract-days, 75 million records; engine time goes back on 1,668 records.
- Conserved-volume books balance after every event.
- Reversal rate, measured without the simulator: 89-93% at ≥ 1 ms, 80-86% at ≥ 100 ms.
- The Codex handoff's numbers were reproduced to five decimals.

## 4. Withdrawn or corrected claims

1. **Literature gain** of +0.04-0.12 tick over B0 (BEAT_OBI) is too high: it assumed B0 costs about 0.4 tick (B0_REPLAY).
2. **Slicing and the 32% aggregate** are invalid (overfill bug). After the fix the surviving combination was B1 (CLAUDE.md, BEYOND_B1).
3. **"B1 is the optimum"** (OPTIMAL) carries a superseded notice: optimal only for a patient, uninformed order with no impact.
4. **First test read** 20.4% [9.1, 29.4] → 19.2% [7.0, 28.3] (erratum). ZT 49.7 → 48.7; no crossing-add -0.2 → -2.2; half 16.7 → 15.3.
5. **Reversal "91-94%"** included flickers under 1 ms → 89-93% at ≥ 1 ms (VERIFY).
6. **B1's large-order edge:** from 10k the replay cannot rank B0 and B1 (VERIFY, CALIBRATED).
7. **CALIBRATED first version** said results to 10k were "no longer sensitive to the lone-quote assumption": too strong; B1 leads clearly only to 5k (2.5k in ZF).
8. **C1's break-even explanation** mixed two events: withdrawn. At B0's trigger the probability is 0.89-0.92 against a 0.92-0.94 break-even.
9. **"B0 + follow never worse"** is false by size: -0.01 to -0.05 mbp at 5k-10k under full credit and no advance.
10. **Follow step recommendation** (FOLLOW §6: "10k and above: add the follow step", "B1 + follow best estimate", "B0 + follow no-regret") is withdrawn. Its gains come from the fill model refusing a lone fill and then letting B0 cross at the same price.
11. **"Nothing we tried beats B1" (C8)** is reworded: B1 + follow beats B1 at 1k-2.5k in the central world on test days. C6 was withdrawn and rewritten.
12. **C7's informed crossover** "75-80%" → 77-82% (1k-2.5k, full/central) and 67-69% (2.5k, no advance/R0). C7 used older results, and its no-credit row also removed aggressor remainders.
13. **Smaller corrections:** AUC "0.87" could not be traced (measured 0.81-0.87); ZT match rate 96% → 95.4%; arrivals run to 15:00, not 14:56; the earlier models used 16 features, not six.
14. **Record-keeping:**
    - The test window grew from 12-04 to 12-11 without updating PLAN. On the 8 original days the R0 5k result is -0.22 mbp instead of +0.07.
    - B0's test-day cost was seen before B1 was registered.
    - Report formulas differ (seed 3 with a mean of cell cuts vs seed 2 with a ratio of mean costs), giving 1-2 point differences.
    - CONCLUSIONS B3 said "three looks"; it became four after the hold read.
15. **Receive-clock costs were too low** (B1 by 32-39%, B0 by 21-27%). B1 saves "about a fifth" of B0's cost, not 30%.
16. **Fresh level** was mostly a clock artefact (-0.0137 → -0.0046); "not a candidate any more", later a lead only.
17. **Hold place** failed its registered read. The 50 ms wait is "dead". The unconditional hold went from -0.0119 to +0.0131.
18. **Deadline result:** BEYOND §12 said it was "from the old clock and has not been re-run". STRATEGY §4 (later) gives the exchange-clock table: B1 - B0 +0.0192 at 10 s … -0.0100 at 30 min.
19. **Large orders** "-63% at 50k" → 38% with volume conserved; the half-cost test fails once volume is conserved. "Absorb" is described as one-sided. Q50, Q100 and the adaptive and level-following clip rows are withdrawn as evidence.
20. **STRATEGY cells replayed before the final B2/B0C definitions** (the earlier B2 clipped from 45 s) were relabelled with B0's column; the originals are in `runs/playbook2/old/` *(root)*.
21. **Codex handoff:**
    - The 49.6% hold variant "was never a confirmed half-cost strategy" (test-implied ~25%).
    - The display-cap 49.8% is "fragile".
    - The handoff noted the `EXEC-BEYOND-*` trials were absent at review time; they were later committed (30 rows).
22. **`select_cross.py` look-ahead** (session-median scaling) was confirmed; the FAIL verdict stands.
23. **ZT allocation:** "40/60 unverified" (OPTIMAL) → K algorithm verified at 95.4%.
24. **Grok's arithmetic slip:** it called 0.018 "almost the oracle" for ZN, where the oracle is 0.007 (BRAINSTORM).
25. **Values that disagree between files (both kept):**
    - H2 development: -0.0119 [-0.0154, -0.0083] in BEYOND (07:03, exact wake-ups) vs -0.0114 [-0.0151, -0.0077] in PREREG_HOLD (03:21, event timers).
    - Follow step central: +4.16 (study), +4.05 (the study's XRK approximation), +3.87 (Claude's re-run in FOLLOW, later).
    - B1/B0 at 1k: 0.0362 / 0.0461 (STRATEGY small cell, per-minute arrivals) vs 0.0374 / 0.0475 (STRATEGY final cell, 2-minute arrivals).
    - Fresh sessions: 18 (CLAUDE.md, 17:33) vs 17 (PREREG amendments 18:05, DATA_QUOTE 18:06, both later).

## 5. Things explicitly NOT to claim (CLAUDE.md)

- Do NOT describe B1 as "the optimum" or "confirmed 20%" without the qualifications: small orders only, deadline, lone-quote fill rule, no impact, uninformed parents.
- Do NOT call B1 + follow "confirmed": it turns on the adverse-only world and has no market impact.
- Do NOT say "do not cross is the best plan"; do NOT recommend the follow step.
- Crossing by time left: small effect, chosen in-sample: do NOT call it confirmed.
- Fresh level: do NOT call it confirmed or recommend it.
- Hold place: do NOT call it confirmed (in-sample). After the read: DO NOT READ THE 13 TEST DAYS AGAIN FOR THE HOLD FAMILY.
- Do NOT pick the variant that would have passed and call it confirmed (40% front, ZN/ZF only, no UB).
- Do NOT present the replay's 50-63% as a live expectation; do NOT call B2's large-order part confirmed; the fill world decides its size.
- Related "never" rules in CLAUDE.md:
  - Never write `runs/fresh_days.txt` before all sessions are in.
  - Never commit the why_b1 page (calibration curve plus accuracy would reveal the threshold).
  - Commit the order-lifetime notebook only without outputs.
  - B0 parameters live only in `private/desk_algo.toml`.
  - When stopping a replay, kill its workers.