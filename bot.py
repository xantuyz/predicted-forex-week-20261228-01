#!/usr/bin/env python3
"""Live bot for predicted-forex-week-01 (five forex trading days).

Gamma-10 MPPM punishes daily variance hard, so the design goal is a
small, steady, positive return on as many of the five 5pm-New-York
splits as possible rather than one big day:

* four liquid majors only (EUR-USD, GBP-USD, AUD-USD, USD-CAD on
  Kraken), long or short with the intraday trend, never both ways;
* gross exposure capped near 42% of equity (15% in any one pair, well
  under the venue's 25%-of-equity single-order cap and its 5% major
  margin), scaled down pair by pair when realized volatility is hot;
* flat by 21:35 UTC every day, ahead of the 21:55-22:15 UTC rollover
  pause and the 22:00 UTC split cut, so no overnight financing or
  gap variance lands in the next split;
* day stop -0.25%, profit lock armed at +0.30% with a +0.08% floor,
  half trimmed at +0.55%;
* if the trend gate keeps the bot flat, small EUR-USD round trips
  still earn the >=10 window fills the hard gate requires;
* every race order is tagged mf1.<commit8>.<n> with the counter
  persisted to the state file BEFORE the order is sent.

The venue serves no quotes, so signals use Yahoo's public 15m chart;
risk decisions use venue equity.  Stdlib only.  Without COMMIT8 the
bot is watch-only and places no orders.
"""
import json
import math
import os
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.predicted.gg"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
CREDS = os.environ.get(
    "PREDICTED_CREDS",
    os.path.expanduser("~/workspace/makefun/predicted-forex-week-01-agent.json"))
STATE = os.environ.get(
    "BOT_STATE",
    os.path.expanduser("~/workspace/makefun/predicted-forex-week-01-bot-state.json"))
COMMIT8 = os.environ.get("COMMIT8", "").strip()

# (label, first tradable instant, flatten-by instant) in UTC.  Each
# forex day runs to 17:00 New York (22:00 UTC); trading resumes after
# the 21:55-22:15 UTC rollover pause.  The market is shut from
# 31 Dec 22:00 UTC to 3 Jan 22:00 UTC, so the last day starts then.
DAYS = [
    ("2026-12-28", "2026-12-27T22:20:00Z", "2026-12-28T21:35:00Z"),
    ("2026-12-29", "2026-12-28T22:20:00Z", "2026-12-29T21:35:00Z"),
    ("2026-12-30", "2026-12-29T22:20:00Z", "2026-12-30T21:35:00Z"),
    ("2026-12-31", "2026-12-30T22:20:00Z", "2026-12-31T21:35:00Z"),
    ("2027-01-04", "2027-01-03T22:20:00Z", "2027-01-04T21:35:00Z"),
]
# venue symbol -> (Yahoo ticker, share of the gross budget)
PAIRS = {
    "EUR-USD.KRAKEN": ("EURUSD=X", 0.30),
    "GBP-USD.KRAKEN": ("GBPUSD=X", 0.27),
    "AUD-USD.KRAKEN": ("AUDUSD=X", 0.20),
    "USD-CAD.KRAKEN": ("USDCAD=X", 0.23),
}
GROSS = 0.42            # target gross notional, fraction of equity
PAIR_CAP = 0.15         # hard per-pair notional cap, fraction of equity
MAX_ORDERS = 120
STOP = -0.0025
LOCK_ARM, LOCK_FLOOR, TRIM_AT = 0.0030, 0.0008, 0.0055


def parse(ts):
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def now():
    return datetime.now(timezone.utc)


def log(msg):
    print(now().strftime("%Y-%m-%dT%H:%M:%SZ"), msg, flush=True)


def in_rollover_pause(moment):
    """No venue orders 16:55-17:15 New York = 21:55-22:15 UTC."""
    mins = moment.hour * 60 + moment.minute
    return 21 * 60 + 55 <= mins < 22 * 60 + 15


def unit_usd(symbol, price):
    """USD value of one unit of base currency at this pair price."""
    base, quote = symbol.split(".")[0].split("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(symbol)


class Venue:
    def __init__(self, key):
        self.key = key

    def call(self, method, path, body=None):
        cmd = ["curl", "-sS", "-X", method, "-A", UA,
               "-H", "Authorization: Bearer " + self.key,
               "-w", "\n%{http_code}", API + path]
        data = None
        if body is not None:
            cmd += ["-H", "Content-Type: application/json",
                    "--data-binary", "@-"]
            data = json.dumps(body).encode()
        out = subprocess.run(cmd, input=data, capture_output=True, timeout=45)
        text = out.stdout.decode("utf-8", "replace")
        payload, _, code = text.rpartition("\n")
        try:
            parsed = json.loads(payload) if payload.strip() else {}
        except ValueError:
            parsed = {}
        return int(code or 0), parsed

    def equity(self):
        code, acct = self.call("GET", "/v1/account")
        if code != 200:
            raise RuntimeError(f"account HTTP {code}")
        return float(acct["equity"]), float(acct.get("cash", 0))

    def positions(self):
        """Signed base-currency quantity per symbol (short is negative)."""
        code, pos = self.call("GET", "/v1/positions")
        if code != 200:
            raise RuntimeError(f"positions HTTP {code}")
        held = {}
        for item in pos.get("items", []):
            qty = float(item.get("qty", 0))
            if qty:
                held[item["symbol"]] = qty
        return held

    def listed_fx(self):
        code, doc = self.call("GET", "/v1/instruments?asset_class=fx")
        if code != 200:
            return None
        items = doc.get("items") or doc.get("instruments") or []
        return {str(i.get("symbol")) for i in items if i.get("symbol")}

    def tagged_fills(self):
        code, page = self.call("GET", "/v1/orders?limit=200")
        if code != 200:
            return None
        prefix = f"mf1.{COMMIT8}."
        return sum(1 for o in page.get("items", [])
                   if str(o.get("client_order_id", "")).startswith(prefix)
                   and float(o.get("filled_qty") or 0) > 0)


def bars(ticker):
    """Recent 15m closes from Yahoo (the venue serves no market data)."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(ticker) + "?interval=15m&range=5d")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        doc = json.loads(resp.read())
    result = doc["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [c for c in closes if c]


def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def rsi(values, span=14):
    if len(values) < span + 1:
        return 50.0
    gains = losses = 0.0
    for a, b in zip(values[-span - 1:-1], values[-span:]):
        diff = b - a
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def daily_vol(closes):
    """Realized vol of the last day of 15m bars, as a daily figure."""
    tail = closes[-97:]
    if len(tail) < 24:
        return 0.0
    rets = [math.log(b / a) for a, b in zip(tail, tail[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(96)


def signal():
    """Return (signed target fraction per pair, prices, note)."""
    targets, prices, notes = {}, {}, []
    for sym, (ticker, weight) in PAIRS.items():
        closes = bars(ticker)
        prices[sym] = closes[-1]
        fast, slow = ema(closes, 12), ema(closes, 48)
        mom = closes[-1] / closes[-17] - 1.0 if len(closes) > 17 else 0.0
        score = 0
        score += 1 if fast > slow else -1
        score += 1 if closes[-1] > slow else -1
        score += 1 if mom > 0.0004 else (-1 if mom < -0.0004 else 0)
        r = rsi(closes)
        if r > 76:
            score -= 1                      # stretched long: one vote less
        elif r < 24:
            score += 1                      # stretched short: one vote less
        if abs(score) < 2:
            targets[sym] = 0.0
        else:
            frac = GROSS * weight * min(1.0, abs(score) / 3.0)
            if daily_vol(closes) > 0.009:   # hot pair: half size
                frac *= 0.5
            targets[sym] = math.copysign(min(frac, PAIR_CAP), score)
        notes.append(f"{sym.split('.')[0]} s{score:+d} {targets[sym]:+.1%}")
    return targets, prices, " ".join(notes)


class Bot:
    def __init__(self):
        with open(CREDS) as fh:
            self.venue = Venue(json.load(fh)["api_key"])
        self.state = self.load()
        self.last_signal = 0.0
        self.targets, self.prices = {}, {}
        self.listed = None

    def load(self):
        try:
            with open(STATE) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"counter": 0, "orders": 0, "fills": 0, "history": []}

    def save(self):
        tmp = STATE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.state, fh, indent=1)
        os.replace(tmp, STATE)

    def order(self, symbol, side, qty, reason):
        qty = math.floor(abs(qty) * 100) / 100.0
        if qty <= 0:
            return False
        if not COMMIT8:
            log(f"watch-only, would {side} {qty:.2f} {symbol} ({reason})")
            return False
        if in_rollover_pause(now()):
            log(f"rollover pause, holding {side} {symbol} ({reason})")
            return False
        if self.state["orders"] >= MAX_ORDERS:
            log("order cap reached")
            return False
        self.state["counter"] += 1
        tag = f"mf1.{COMMIT8}.{self.state['counter']}"
        self.save()                          # counter first: idempotent tags
        code, resp = self.venue.call("POST", "/v1/orders", {
            "asset_class": "fx", "symbol": symbol, "side": side,
            "type": "market", "qty": f"{qty:.2f}",
            "time_in_force": "gtc", "client_order_id": tag})
        self.state["orders"] += 1
        order = resp.get("order", {})
        self.state["history"].append(
            {"tag": tag, "symbol": symbol, "side": side, "qty": qty,
             "reason": reason, "http": code,
             "order_id": order.get("id"), "status": order.get("status")})
        self.save()
        log(f"order {tag} {side} {qty:.2f} {symbol} ({reason}) "
            f"HTTP {code} status={order.get('status')}")
        return code in (200, 201, 202)

    def flatten(self, reason):
        """Close every open fx position; never touch anything else."""
        try:
            held = self.venue.positions()
        except Exception as exc:
            log(f"flatten: positions read failed {exc}")
            return False
        done = True
        for sym, qty in sorted(held.items()):
            if sym in PAIRS or sym.endswith((".KRAKEN", ".MASSIVE_FX")):
                side = "sell" if qty > 0 else "buy"
                done = self.order(sym, side, abs(qty), reason) and done
        return done

    def rebalance(self, equity):
        """Trade each pair toward its signed target notional."""
        try:
            held = self.venue.positions()
        except Exception as exc:
            log(f"rebalance: positions read failed {exc}")
            return
        band = max(1200.0, 0.015 * equity)   # ignore dust deltas
        for sym in PAIRS:
            price = self.prices.get(sym)
            if not price:
                continue
            unit = unit_usd(sym, price)
            want = equity * self.targets.get(sym, 0.0) / unit
            delta = want - held.get(sym, 0.0)
            if abs(delta) * unit < band:
                continue
            opening = abs(want) > abs(held.get(sym, 0.0))
            if opening and self.listed is not None and sym not in self.listed:
                log(f"{sym} not in the venue fx list; not opening")
                continue
            self.order(sym, "buy" if delta > 0 else "sell",
                       abs(delta), "rebalance")

    def day_state(self, label):
        st = self.state.get("day")
        if not st or st.get("label") != label:
            st = {"label": label, "start_equity": None, "stopped": False,
                  "locked": False, "trimmed": False, "fallback_cycles": 0,
                  "fallback_sell_at": None, "flattened": False}
            self.state["day"] = st
            self.save()
        return st

    def run_day(self, label, start_ts, flat_ts):
        st = self.day_state(label)
        self.listed = self.venue.listed_fx()
        log(f"day {label}: venue fx list "
            f"{sorted(self.listed) if self.listed else 'unread'}")
        while now() < flat_ts or (not st["flattened"]
                                  and now() < parse(label + "T21:50:00Z")):
            moment = now()
            try:
                equity, _cash = self.venue.equity()
            except Exception as exc:
                log(f"equity read failed: {exc}")
                time.sleep(60)
                continue
            if st["start_equity"] is None:
                st["start_equity"] = equity
                self.save()
                log(f"day {label} start equity {equity:.2f}")
            ret = equity / st["start_equity"] - 1.0
            fills = self.venue.tagged_fills()
            if fills is not None:
                self.state["fills"] = fills
            log(f"equity {equity:.2f} day {ret:+.3%} "
                f"fills {self.state['fills']}")

            if moment >= flat_ts:
                if self.flatten("day-cut flatten"):
                    st["flattened"] = True
                    self.save()
                time.sleep(60)
                continue

            # Risk exits first, from venue equity alone.
            if ret <= STOP and not st["stopped"]:
                log(f"day stop at {ret:+.3%}")
                self.flatten("day stop")
                st["stopped"] = True
                self.save()
            elif ret >= LOCK_ARM:
                st["locked"] = True
                self.save()
            if st["locked"] and ret <= LOCK_FLOOR and not st["stopped"]:
                log(f"profit lock exit at {ret:+.3%}")
                self.flatten("profit lock")
                st["stopped"] = True
                self.save()
            if ret >= TRIM_AT and not st["trimmed"] and not st["stopped"]:
                try:
                    for sym, qty in sorted(self.venue.positions().items()):
                        if sym in PAIRS and abs(qty) > 0:
                            side = "sell" if qty > 0 else "buy"
                            self.order(sym, side, abs(qty) / 2, "trim half")
                except Exception as exc:
                    log(f"trim failed: {exc}")
                st["trimmed"] = True
                self.save()

            # Fallback round-trip exit, whatever the trend says.
            if st["fallback_sell_at"] and moment.timestamp() >= st["fallback_sell_at"]:
                self.flatten("fallback exit")
                st["fallback_sell_at"] = None
                self.save()

            if time.time() - self.last_signal >= 300:
                self.last_signal = time.time()
                try:
                    self.targets, self.prices, note = signal()
                    log("signal " + note)
                except Exception as exc:
                    log(f"signal failed: {exc}")

            if not st["stopped"] and self.prices \
                    and not st["fallback_sell_at"]:
                if any(self.targets.values()):
                    self.rebalance(equity)
                elif (moment.hour >= 16 and self.state["fills"] < 14
                      and st["fallback_cycles"] < 2 and ret > -0.0015):
                    # Flat day: small round trips still earn window fills.
                    sym = "EUR-USD.KRAKEN"
                    qty = 5000.0 / unit_usd(sym, self.prices[sym])
                    if self.order(sym, "buy", qty, "fallback entry"):
                        st["fallback_cycles"] += 1
                        st["fallback_sell_at"] = moment.timestamp() + 35 * 60
                        self.save()
            time.sleep(60)
        log(f"day {label} done, fills {self.state['fills']}")

    def run(self):
        log(f"bot up commit8={COMMIT8 or '(watch-only)'} "
            f"counter={self.state['counter']} fills={self.state['fills']}")
        for label, start_s, flat_s in DAYS:
            start_ts, flat_ts = parse(start_s), parse(flat_s)
            if now() >= parse(label + "T21:50:00Z"):
                continue
            while now() < start_ts:
                log(f"waiting for forex day {label} from {start_s}")
                time.sleep(min(900, max(30, (start_ts - now()).total_seconds())))
            self.run_day(label, start_ts, flat_ts)
        log("all five forex days done")


if __name__ == "__main__":
    Bot().run()
