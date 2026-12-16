"""Idea H as it is against idea H that skips breakouts weaker than 0.32 ATR.

Idea H risks 0.5% on breakouts at or below 0.32 ATR beyond the channel. The variant
refuses those candidates instead; the rest of the bar's candidates go through the same
admission (soft sizing, sharing, every limit). Both on trend_portfolio_tp15_pause_h.toml
with $10,000, Jan 2021 to Nov 2026, on the original 11 and the two unseen groups of the
new-coin test (docs/new-coins-test.md), every coin treated as listed.

    python scripts/research_idea_h_skip_weak.py

Writes docs/reports/idea-h-skip-weak.json.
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
import signal_bot.research.portfolio as P  # noqa: E402
from signal_bot.provenance import git_info  # noqa: E402
from signal_bot.research.experiment import load_config  # noqa: E402
from signal_bot.risk.portfolio import Admission  # noqa: E402

CUT = 0.32
REAL_ADMIT = P.admit


def admit_skip_weak(state, candidates, limits):
    cands = list(candidates)
    weak = [c for c in cands if c.strength < CUT]
    strong = [c for c in cands if c.strength >= CUT]
    return REAL_ADMIT(state, strong, limits) + [Admission(c, False, "weak_breakout") for c in weak]


def main() -> None:
    cfg_h = load_config(R.PAUSE_H)
    cfg_h["sizing"]["initial_equity"] = 10_000.0
    cfg_h["portfolio"]["min_breakout_strength"] = 0.0  # idea H as tested; the variant skips by hand
    sets = {"11": R.ORIGINAL, "A": R.GROUP_A, "B": R.GROUP_B}
    data = R.load_all(R.ORIGINAL + R.GROUP_A + R.GROUP_B)
    out: dict = {"meta": {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          "git": git_info(), "span": [R.START, R.END], "cut_atr": CUT}}
    try:
        for name, syms in sets.items():
            out[name] = {}
            for variant, admit in (("idea H", REAL_ADMIT), ("skip weak", admit_skip_weak)):
                P.admit = admit
                cfg = copy.deepcopy(cfg_h)
                cfg["universe"]["symbols"] = syms
                cfg["universe"]["contracts"] = R.UNIVERSE
                run = P.run_portfolio(cfg, [data[s] for s in syms], start=R.START, end=R.END,
                                      respect_listing=False, _cache={})
                c = pd.Series([e for _, e in run.curve], index=[R.utc(t) for t, _ in run.curve])
                rs = [t.realized_r for t in run.trades]
                res: dict = {
                    "trades": len(rs),
                    "avg_r": round(sum(rs) / len(rs), 4),
                    "win_pct": round(100 * sum(r > 0 for r in rs) / len(rs), 1),
                    "halted": run.refusals.get("portfolio_drawdown_halt", 0) > 0,
                    "weak_candidates_refused": run.refusals.get("weak_breakout", 0),
                    "final_equity": round(float(c.iloc[-1]), 2),
                }
                for pname, (a, b) in R.PERIODS.items():
                    cc = c[(c.index >= R.utc(a)) & (c.index < R.utc(b))]
                    if len(cc) > 1:
                        res[pname] = {"ret_pct": round((cc.iloc[-1] / cc.iloc[0] - 1) * 100, 1),
                                      "max_dd_pct": round(((cc / cc.cummax()) - 1).min() * 100, 1)}
                out[name][variant] = res
                w = res["whole"]
                print(f"{name:3s} {variant:9s} {w['ret_pct']:+8.1f}% dd {w['max_dd_pct']:6.1f}% "
                      f"trades {res['trades']:5d} avgR {res['avg_r']:+.3f} halted {res['halted']}", flush=True)
    finally:
        P.admit = REAL_ADMIT
    Path("docs/reports/idea-h-skip-weak.json").write_text(json.dumps(out, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
