"""Contract specs for the research universe from Binance USD-M futures (public, no key).

    python scripts/build_binance_universe.py

Writes signal_bot/research/binance_universe.json in the format of load_universe() in
signal_bot/research/portfolio.py, using the same conventions as the live Binance adapter
(signal_bot/execution/binance_adapter.py): one contract is one LOT_SIZE stepSize of the coin,
the position limit is MARKET_LOT_SIZE maxQty (or LOT_SIZE maxQty) in steps, and the
listing time is Binance's onboardDate.  min_qty and min_notional are recorded for reference;
the research simulator does not check them (a trade below one step is already refused).
"""

from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from signal_bot.binance.client import parse_rules  # noqa: E402

URL = "https://fapi.binance.com/fapi/v1/exchangeInfo"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT", "ADAUSDT",
           "LINKUSDT", "LTCUSDT", "AVAXUSDT", "DOTUSDT"]
OUT = Path(__file__).resolve().parent.parent / "signal_bot" / "research" / "binance_universe.json"


def main() -> None:
    req = urllib.request.Request(URL, headers={"User-Agent": "research-client/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        info = json.loads(r.read())
    rules, missing = parse_rules(info, SYMBOLS)
    if missing:
        raise SystemExit(f"not trading on Binance USD-M: {missing}")
    onboard = {row["symbol"]: row.get("onboardDate") for row in info["symbols"]}
    products = []
    for s in SYMBOLS:
        r = rules[s]
        cap = r.market_max_qty or r.max_qty
        products.append({
            "binance_symbol": s,
            "contract_value": format(r.step_size.normalize(), "f"),
            "position_size_limit": int((cap / r.step_size).to_integral_value(ROUND_DOWN)) if cap else None,
            "launch_time": datetime.fromtimestamp(onboard[s] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tick_size": format(r.tick_size.normalize(), "f"),
            "min_qty": format(r.min_qty.normalize(), "f"),
            "min_notional": format(r.min_notional.normalize(), "f"),
        })
    doc = {
        "source": f"GET {URL}",
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "Binance USD-M perpetuals. contract_value = LOT_SIZE stepSize (one contract = one step, "
                "as the live Binance adapter sizes); position_size_limit = MARKET_LOT_SIZE maxQty in steps; "
                "launch_time = onboardDate.",
        "products": products,
    }
    OUT.write_text(json.dumps(doc, indent=1) + "\n")
    for p in products:
        print(p)


if __name__ == "__main__":
    main()
