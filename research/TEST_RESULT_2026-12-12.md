# Test result: B1 (`wide_never`) against B0 on the untouched test days

Claude, 2026-12-12. This is the one read pre-registered in `research/PREREG_FINAL_2026-12-12.md`
(commit 6ab3b11, pushed before the run).
- **Days:** 13 sessions, 2026-11-23..12-11 (11-26 and 11-27 excluded).
- **Arrivals:** seed 3, uniform over each 5-minute window.
- **Latency:** 1 ms.
- **Cost:** before fees.

## Verdict

- **B1 beats B0.**
  - The primary cut (equal weight over ZN, ZF, ZB and UB × six sizes) is **20.4%**, with a 95% day
    bootstrap interval of **9.1-29.4%**. The development estimate was 22.6% (14.8-30.3).
  - All 24 FIFO cells are positive.
  - ZT (pro-rata model): **49.7%** (38.6-60.8).
- **B1 does not halve B0's cost.** The pre-registered 50% claim fails for the FIFO contracts.
- **The DV01-weighted FIFO cut is 15.0%.** It is lower because large orders gain less.
- **Latency.** 0.5 ms: 17.9% (4.2-28.5). 2 ms: 19.5% (9.5-27.9).
- **Stress twins** (each policy against B0 under the same stress, FIFO, equal weight):

  | Stress | Cut |
  |---|---|
  | No advance on cancels ahead | 11.7% |
  | Half fill credit | 14.7% |
  | Half crossing-add credit | 16.7% |
  | **No crossing-add credit** | **−0.2%** |

  The gain depends on fills from opposite orders arriving at our lone resting price. Half credit
  keeps most of it.
- **Tails and time.**
  - p99 is unchanged (1.5 ticks).
  - p95 rises in UB (0.72 against 0.50), ZF (0.97) and ZT (1.18).
  - The median fill time rises by 3-10 s.
  - Stops are negligible.

## Full output
```
test: wide_never vs B0, 13 days
PRIMARY (FIFO 24 cells, equal weight): 20.4%  95% CI [9.1, 29.4]
ZT (pro-rata model): 49.7%  95% CI [38.6 60.8]
By cell (% cut):
dv01_k  1.0   2.5   5.0   10.0  25.0  50.0
root                                      
UB      22.7  19.3  15.7  13.3  11.9  12.7
ZB      40.9  32.9  25.0  19.7  14.8  13.1
ZF      37.7  29.6  23.8  17.2  18.9  15.8
ZN      23.3  20.4  15.8  18.1  13.9  14.3
ZT      69.2  61.9  55.2  46.9  35.4  29.9
Day-clustered t by cell:
dv01_k  1.0   2.5   5.0   10.0  25.0  50.0
root                                      
UB       1.6   1.4   1.3   1.4   1.7   2.1
ZB       2.4   2.2   1.9   1.7   1.9   2.7
ZF       3.0   2.7   2.5   2.0   4.0   4.3
ZN       1.1   1.2   1.0   1.3   1.3   1.9
ZT       7.0   7.1   6.8   6.1   5.6   6.9
STRESS_noadv: FIFO cut 11.7%
STRESS_noxadd: FIFO cut -0.2%
STRESS_h50: FIFO cut 14.7%
XA50: FIFO cut 16.7%

DV01-weighted FIFO cut: 15.0%
                   p95    p99  dur_med  dur_p90   stop  tout
policy     root                                             
B0         UB    0.500  1.500   15.420   83.587  0.000   0.0
           ZB    0.500  1.500   20.024  118.568  0.000   0.0
           ZF    0.500  1.500   10.722   62.366  0.000   0.0
           ZN    0.500  1.500   18.156  106.963  0.000   0.0
           ZT    0.500  1.452   11.206   68.500  0.001   0.0
wide_never UB    0.716  1.500   20.418  101.673  0.000   0.0
           ZB    0.500  1.500   24.354  134.114  0.000   0.0
           ZF    0.969  1.500   14.413   74.439  0.000   0.0
           ZN    0.500  1.500   21.460  116.140  0.000   0.0
           ZT    1.179  1.500   20.942  106.043  0.001   0.0
orders per policy: {'B0': 65520, 'STRESS_h50_B0': 65520, 'STRESS_h50_wide_never': 65520, 'STRESS_noadv_B0': 65520, 'STRESS_noadv_wide_never': 65520, 'STRESS_noxadd_B0': 65520, 'STRESS_noxadd_wide_never': 65520, 'XA50_B0': 65520, 'XA50_wide_never': 65520, 'touch_never': 65520, 'wide_never': 65520}
```
