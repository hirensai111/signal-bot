"""Idea H off vs on, checked on coins it was never tuned on.

The third bot at 1% with every account rule doubled (trend_portfolio_tp15_pause.toml),
against the same bot with idea H (trend_portfolio_tp15_pause_h.toml), both on $10,000, so
idea H is the only difference. Coin sets are the original 11 and the unseen groups of the
new-coin test (docs/new-coins-test.md), Jan 2021 to Nov 2026, every coin treated as listed.

    python scripts/research_idea_h_new_coins.py

Writes docs/reports/idea-h-new-coins.json.
"""

from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import research_new_coins as R  # noqa: E402
from signal_bot.provenance import git_info  # noqa: E402
from signal_bot.research.experiment import load_config  # noqa: E402
from signal_bot.research.portfolio import run_portfolio  # noqa: E402

# Group A's coins that are established and mostly follow the market (no UNI, HBAR, ICP, SHIB)
A8 = ["BCHUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT", "ATOMUSDT", "NEARUSDT", "FILUSDT", "AAVEUSDT"]
SETS = {
    "11": R.ORIGINAL,
    "A": R.GROUP_A,
    "B": R.GROUP_B,
    "A8": A8,
    "11+A8": R.ORIGINAL + A8,
    "11+A": R.ORIGINAL + R.GROUP_A,
    "11+A+B": R.ORIGINAL + R.GROUP_A + R.GROUP_B,
}


def main() -> None:
    idea_h = load_config(R.PAUSE_H)
    idea_h["sizing"]["initial_equity"] = 10_000.0
    idea_h["portfolio"]["min_breakout_strength"] = 0.0  # idea H as tested, before the skip rule
    bots = {"flat": R.doubled(R.THIRD_05), "idea H": idea_h}
    data = R.load_all(R.ORIGINAL + R.GROUP_A + R.GROUP_B)
    out: dict = {"meta": {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          "git": git_info(), "span": [R.START, R.END]}}
    for name, syms in SETS.items():
        out[name] = {}
        for bot, base in bots.items():
            cfg = copy.deepcopy(base)
            cfg["universe"]["symbols"] = syms
            cfg["universe"]["contracts"] = R.UNIVERSE
            run = run_portfolio(cfg, [data[s] for s in syms], start=R.START, end=R.END,
                                respect_listing=False, _cache={})
            c = pd.Series([e for _, e in run.curve], index=[R.utc(t) for t, _ in run.curve])
            rs = [t.realized_r for t in run.trades]
            res = {
                "ret_pct": round((c.iloc[-1] / c.iloc[0] - 1) * 100, 1),
                "max_dd_pct": round(((c / c.cummax()) - 1).min() * 100, 1),
                "trades": len(rs),
                "avg_r": round(sum(rs) / len(rs), 4),
                "halted": run.refusals.get("portfolio_drawdown_halt", 0) > 0,
                "last_entry": str(max(R.utc(t.signal_time) for t in run.trades)),
            }
            out[name][bot] = res
            print(f"{name:7s} {bot:7s} {res['ret_pct']:+8.1f}% dd {res['max_dd_pct']:6.1f}% "
                  f"trades {res['trades']:5d} avgR {res['avg_r']:+.3f} halted {res['halted']}", flush=True)
    Path("docs/reports/idea-h-new-coins.json").write_text(json.dumps(out, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
