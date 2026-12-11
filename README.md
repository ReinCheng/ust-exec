# ust-exec

Execution research for CME Treasury futures: short-horizon ("next tick") prediction from the order
book, and execution policies that minimise implementation shortfall against the arrival mid.

Started 2026-12-11 as a separate project from `ust-alpha` (paused 2026-12-10), which found that
crossing a one-tick book costs about half a tick, resting orders are adversely selected, and the
desk's own execution already beats every replayed policy.

- Plan: [`research/PLAN.md`](research/PLAN.md)
- Rules for every agent: [`AGENTS.md`](AGENTS.md)
- Data (read-only, not in this repo): [`configs/data.toml`](configs/data.toml)

```bash
uv sync --locked
uv run --locked pytest
```
