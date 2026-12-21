"""Out-of-sample test of the trend breakout on coins never used in research.

The coin list, method and pass rules are pre-registered in docs/new-coins-test.md and
the contract specs are frozen in signal_bot/research/new_coins_universe.json.

    python scripts/research_new_coins.py              # both views
    python scripts/research_new_coins.py --only coins # each coin alone
    python scripts/research_new_coins.py --only account

Writes docs/reports/new-coins-test.json and tmp/new_coins_trades.csv.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from signal_bot.provenance import git_info  # noqa: E402
from signal_bot.research.data import load_binance_vision
from signal_bot.research.experiment import load_config
from signal_bot.research.fill_model import CostModel, Sizing, simulate
from signal_bot.research.portfolio import run_portfolio
from signal_bot.research.strategies import TrendBreakout, frame_for
from signal_bot.signals.trend import TrendParams

UNIVERSE = "signal_bot/research/new_coins_universe.json"
ORIGINAL = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT",
            "ADAUSDT", "LINKUSDT", "LTCUSDT", "AVAXUSDT", "DOTUSDT"]
GROUP_A = ["BCHUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT", "ATOMUSDT", "NEARUSDT", "FILUSDT",
           "UNIUSDT", "AAVEUSDT", "HBARUSDT", "ICPUSDT", "1000SHIBUSDT"]
GROUP_B = ["APTUSDT", "OPUSDT", "ARBUSDT", "SUIUSDT", "1000PEPEUSDT"]
START, END = "2021-01-01", "2026-12-01"
LAST_MONTH = "2026-11"
PERIODS = {  # name: (from, until exclusive)
    "2021-01..2025-09": ("2021-01-01", "2025-10-01"),
    "2025-10..2026-09": ("2025-10-01", "2026-10-01"),
    "2026-10..2026-11": ("2026-10-01", "2026-12-01"),
    "whole": (START, END),
}
MAIN = "signal_bot/research/strategies/trend_portfolio_1pct.toml"
MAIN_05 = "signal_bot/research/strategies/trend_portfolio.toml"
THIRD_05 = "signal_bot/research/strategies/trend_portfolio_tp15_pause.toml"
PAUSE_H = "signal_bot/research/strategies/trend_portfolio_tp15_pause_h.toml"
DOUBLED = ("risk_per_trade", "max_open_risk", "max_correlated_risk", "drawdown_reduce",
           "drawdown_halt")


def utc(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def group_of(s: str) -> str:
    return "A" if s in GROUP_A else "B" if s in GROUP_B else "original"


def first_month(symbol: str) -> str:
    """Jan 2021, or the first full month after the Binance listing."""
    for p in json.loads(Path(UNIVERSE).read_text())["products"]:
        if p["binance_symbol"] == symbol and p.get("group"):
            first = (utc(p["launch_time"]) + pd.offsets.MonthBegin(1)).strftime("%Y-%m")
            return max("2021-01", first)
    return "2021-01"


def load_all(symbols: list[str]) -> dict:
    out = {}
    for s in symbols:
        out[s] = load_binance_vision(s, "1h", first_month(s), LAST_MONTH)
        idx = out[s].frame.index
        print(f"  data {s}: {idx[0]:%Y-%m-%d} .. {idx[-1]:%Y-%m-%d}", flush=True)
    return out


def ci95(rs: list[float]) -> list[float] | None:
    if len(rs) < 2:
        return None
    m, se = float(np.mean(rs)), float(np.std(rs, ddof=1) / math.sqrt(len(rs)))
    return [round(m - 1.96 * se, 3), round(m + 1.96 * se, 3)]


def summary(rs: list[float]) -> dict:
    return {
        "trades": len(rs),
        "avg_r": round(float(np.mean(rs)), 4) if rs else None,
        "sum_r": round(float(np.sum(rs)), 2),
        "ci95": ci95(rs),
        "win_pct": round(100 * float(np.mean([r > 0 for r in rs])), 1) if rs else None,
    }


def each_coin_alone(data: dict, rows: list) -> dict:
    exits = {"main_trail": load_config(MAIN), "tp15": load_config(THIRD_05)}
    t0, t1 = utc(START), utc(END)
    out = {}
    for exit_name, cfg in exits.items():
        params = TrendParams.from_mapping(cfg["params"])
        base_cost = CostModel(**cfg.get("costs", {}))
        for mult in (1.0, 1.5):
            cost = base_cost.scaled(mult)
            per = {}
            for s, ds in data.items():
                frame = frame_for(ds, params.timeframe)
                lo, hi = frame.index.searchsorted(t0), frame.index.searchsorted(t1)
                intents = [i for i in TrendBreakout(**params.to_dict()).generate(ds) if lo <= i.bar < hi]
                trades, _ = simulate(frame, intents, cost, Sizing(10_000.0, 0.005, 5.0), s)
                per[s] = [t for t in trades if t.filled]
                if mult == 1.0:
                    rows += [{"view": "alone", "exit": exit_name, "symbol": s, "group": group_of(s),
                              "time": str(utc(t.signal_time)), "side": t.side,
                              "r": round(t.realized_r, 4)} for t in per[s]]
            key = f"{exit_name}@{mult}x"
            out[key] = {}
            for g, syms in (("original", ORIGINAL), ("A", GROUP_A), ("B", GROUP_B)):
                by_coin = {s: summary([t.realized_r for t in per[s]]) for s in syms}
                by_period = {
                    pname: summary([t.realized_r for s in syms for t in per[s]
                                    if utc(a) <= utc(t.signal_time) < utc(b)])
                    for pname, (a, b) in PERIODS.items()
                }
                out[key][g] = {
                    "pooled": summary([t.realized_r for s in syms for t in per[s]]),
                    "coins_positive": sum(1 for s in syms if by_coin[s]["sum_r"] > 0),
                    "coins": len(syms),
                    "by_coin": by_coin,
                    "by_period": by_period,
                }
            a, o = out[key]["A"], out[key]["original"]
            print(f"  alone {key:16s} A: {a['pooled']['trades']} trades avg {a['pooled']['avg_r']:+.3f}R "
                  f"ci {a['pooled']['ci95']} coins+ {a['coins_positive']}/12 | original avg "
                  f"{o['pooled']['avg_r']:+.3f}R coins+ {o['coins_positive']}/11", flush=True)
    return out


def doubled(path: str) -> dict:
    cfg = load_config(path)
    for k in DOUBLED:
        cfg["portfolio"][k] *= 2
    return cfg


def account(data: dict, rows: list) -> dict:
    bots = {
        "main 0.5%": load_config(MAIN_05),
        "third 0.5%": load_config(THIRD_05),
        "main 1%": load_config(MAIN),
        "third 1% doubled": doubled(THIRD_05),
        "pause + H": load_config(PAUSE_H),
    }
    universes = {"11": ORIGINAL, "11+A": ORIGINAL + GROUP_A, "11+A+B": ORIGINAL + GROUP_A + GROUP_B}
    out: dict = {}
    cache: dict = {}
    for bot, base in bots.items():
        out[bot] = {}
        for uname, syms in universes.items():
            cfg = copy.deepcopy(base)
            cfg["universe"]["symbols"] = syms
            cfg["universe"]["contracts"] = UNIVERSE
            run = run_portfolio(cfg, [data[s] for s in syms], start=START, end=END,
                                respect_listing=False, _cache=cache)
            curve = pd.Series([e for _, e in run.curve], index=[utc(t) for t, _ in run.curve])
            res: dict = {"trades": len(run.trades), "refusals": dict(run.refusals),
                         "halted": run.refusals.get("portfolio_drawdown_halt", 0) > 0,
                         "last_entry": str(max((utc(t.signal_time) for t in run.trades), default=""))}
            for pname, (a, b) in PERIODS.items():
                c = curve[(curve.index >= utc(a)) & (curve.index < utc(b))]
                if len(c) > 1:
                    res[pname] = {"ret_pct": round((c.iloc[-1] / c.iloc[0] - 1) * 100, 1),
                                  "max_dd_pct": round(((c / c.cummax()) - 1).min() * 100, 1)}
            for g in ("original", "A", "B"):
                rs = [t.realized_r for t in run.trades if group_of(t.symbol) == g]
                if rs:
                    res[f"trades_{g}"] = summary(rs)
            rows += [{"view": f"account {bot} {uname}", "exit": "", "symbol": t.symbol,
                      "group": group_of(t.symbol), "time": str(utc(t.signal_time)), "side": t.side,
                      "r": round(t.realized_r, 4)} for t in run.trades]
            out[bot][uname] = res
            w, d, h = res["whole"], res["2021-01..2025-09"], res["2025-10..2026-09"]
            print(f"  account {bot:17s} {uname:7s} whole {w['ret_pct']:+8.1f}% dd {w['max_dd_pct']:6.1f}% | "
                  f"21-25 {d['ret_pct']:+7.1f}% dd {d['max_dd_pct']:6.1f}% | 25-26 {h['ret_pct']:+6.1f}% "
                  f"dd {h['max_dd_pct']:6.1f}% | trades {res['trades']}", flush=True)
    return out


def verdict(alone: dict, acct: dict | None) -> dict:
    a, a15 = alone["main_trail@1.0x"]["A"], alone["main_trail@1.5x"]["A"]
    rules = {
        "1 avg >= +0.05R": a["pooled"]["avg_r"] >= 0.05,
        "2 >= 8 of 12 coins positive": a["coins_positive"] >= 8,
        "3 avg > 0 at 1.5x costs": a15["pooled"]["avg_r"] > 0,
    }
    rules = {k: bool(v) for k, v in rules.items()}
    out: dict = {"rules": rules, "edge_holds": all(rules.values())}
    if acct:
        m = acct["main 1%"]
        dev, hold = "2021-01..2025-09", "2025-10..2026-09"

        def worst(u: str) -> float:
            return min(m[u][dev]["max_dd_pct"], m[u][hold]["max_dd_pct"])

        add = {
            "beats 11 in 2021-01..2025-09": m["11+A"][dev]["ret_pct"] > m["11"][dev]["ret_pct"],
            "beats 11 in 2025-10..2026-09": m["11+A"][hold]["ret_pct"] > m["11"][hold]["ret_pct"],
            "worst drop no more than 5 points deeper": worst("11+A") >= worst("11") - 5,
        }
        add = {k: bool(v) for k, v in add.items()}
        out["add_rules"] = add
        out["add_coins"] = out["edge_holds"] and all(add.values())
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["coins", "account"])
    args = ap.parse_args()
    data = load_all(ORIGINAL + GROUP_A + GROUP_B)
    rows: list = []
    result: dict = {"meta": {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             "git": git_info(), "prereg": "docs/new-coins-test.md",
                             "span": [START, END]}}
    if args.only != "account":
        result["each_coin_alone"] = each_coin_alone(data, rows)
    if args.only != "coins":
        result["shared_account"] = account(data, rows)
    if "each_coin_alone" in result:
        result["verdict"] = verdict(result["each_coin_alone"], result.get("shared_account"))
        print("verdict:", json.dumps(result["verdict"]), flush=True)
    Path("docs/reports").mkdir(parents=True, exist_ok=True)
    Path("docs/reports/new-coins-test.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    Path("tmp").mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv("tmp/new_coins_trades.csv", index=False)


if __name__ == "__main__":
    main()
