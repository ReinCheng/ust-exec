# ust-exec

Execution research for CME Treasury futures: short-horizon ("next tick") prediction from the order
book, and execution policies that minimise implementation shortfall against the arrival mid.

Started 2026-12-11 as a separate project from `ust-alpha` (paused 2026-12-10), which found that
crossing a one-tick book costs about half a tick, resting orders are adversely selected, and the
desk's own execution already beats every replayed policy.

- Plan: [`research/PLAN.md`](research/PLAN.md)
- Where it stands: [`research/CONCLUSIONS_2026-12-13.md`](research/CONCLUSIONS_2026-12-13.md) (claims and
  assumptions) and [`research/VERIFY_CODEX_2026-12-13.md`](research/VERIFY_CODEX_2026-12-13.md) (three
  independent reviews of them)
- Latest study: [`research/TIME_LEFT_2026-12-13.md`](research/TIME_LEFT_2026-12-13.md) (a rule that
  crosses by the time left to the deadline, and where a patient order's cost comes from;
  development days, exploratory; its read on new data is pre-registered in
  [`research/PREREG_TIME_LEFT_2026-12-13.md`](research/PREREG_TIME_LEFT_2026-12-13.md))
- Rules for every agent: [`AGENTS.md`](AGENTS.md)
- Data (read-only, not in this repo): [`configs/data.toml`](configs/data.toml)

```bash
uv sync --locked
uv run --locked pytest
```

## See one order being worked

[`notebooks/order_lifetime.ipynb`](notebooks/order_lifetime.ipynb) replays one parent order on the
order book under two or three rules and draws what each did with it: the book at every price, the
weighted mid, each child order where it rests, each cross, each fill, the queue ahead of it, and
the book as numbers at each moment (a slider steps through them). Orders are drawn at random from
the development days, or set by hand.

```bash
uv run --locked jupyter lab notebooks/order_lifetime.ipynb
```

The code is in `src/ustexec/lifetime.py` (the trace), `src/ustexec/lifeplot.py` (the Plotly
figures) and `src/ustexec/rules.py` (the named rules and fill worlds). The notebook needs the order
book data and the desk's parameters, which are not in this repository, and it is kept **without
outputs**: its figures draw those parameters, so the commit hook refuses a notebook that has any
(`uv run --locked jupyter nbconvert --clear-output --inplace notebooks/*.ipynb` clears them).
