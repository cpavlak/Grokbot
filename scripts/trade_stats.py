#!/usr/bin/env python3
"""Open positions and closed-trade stats for one account entry in ytd.json.

Shared by both daily updates:
  * the GitHub job (scripts/update_grokbot.py) imports build() for the "Grokbot" entry;
  * Claude's 4:01 PM task saves the Public Holdings get_portfolio and get_history results
    as JSON files and runs:  python3 scripts/trade_stats.py "Cody's account" portfolio.json history.json

Only public-safe fields are written: symbol, a readable label, quantity, prices, value, gain and
days held. Account numbers, order IDs and transaction IDs are never copied into ytd.json.

Closed trades are round trips: a trade opens when a symbol's quantity leaves zero and closes when
it returns to zero. Its P&L is the net cash in minus the net cash out over that round trip (fees
included when Public reports them). Only round trips that close in the current year count.
"""
import datetime as dt
import json
import re
import sys

OSI = re.compile(r"^([A-Z.]{1,6})\s*(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def num(v):
    try:
        return float(str(v).replace("$", "").replace(",", ""))
    except (TypeError, ValueError):
        return None


def option_label(symbol):
    m = OSI.match(symbol.replace(" ", ""))
    if not m:
        return None, None
    root, yy, mm, dd, cp, strike = m.groups()
    k = int(strike) / 1000
    ks = ("%d" % k) if k == int(k) else ("%g" % k)
    return root, f"{MONTHS[int(mm) - 1]} {int(dd)} ${ks} {'Call' if cp == 'C' else 'Put'}"


def day(ts):
    """ISO timestamp -> date in New York."""
    if not ts:
        return None
    try:
        from zoneinfo import ZoneInfo
        t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if t.tzinfo is None:
            return t.date()
        return t.astimezone(ZoneInfo("America/New_York")).date()
    except ValueError:
        return None


def positions(portfolio, today):
    out = []
    for p in portfolio.get("positions") or []:
        inst = p.get("instrument") or {}
        sym = str(inst.get("symbol") or p.get("symbol") or "").strip()
        if not sym:
            continue
        qty = num(p.get("quantity")) or 0
        if not qty:
            continue
        typ = str(inst.get("type") or p.get("type") or "").upper()
        root, olabel = option_label(sym)
        is_opt = "OPTION" in typ or olabel is not None
        mult = 100 if is_opt else 1
        value = num(p.get("currentValue"))
        last = num((p.get("lastPrice") or {}).get("lastPrice") if isinstance(p.get("lastPrice"), dict) else p.get("lastPrice"))
        cb = p.get("costBasis") or {}
        cost = num(cb.get("totalCost"))
        if value is None and last is not None:
            value = last * qty * mult
        if last is None and value is not None:
            last = value / (qty * mult)
        avg = cost / (abs(qty) * mult) if cost is not None and qty else num(cb.get("unitCost"))
        gain = num(cb.get("gainValue"))
        if gain is None and value is not None and cost is not None:
            gain = value - cost
        gain_pct = num(cb.get("gainPercentage"))
        if gain_pct is None and gain is not None and cost:
            gain_pct = gain / abs(cost) * 100
        opened = day(p.get("openedAt"))
        held = (today - opened).days if opened else None
        q = abs(qty)
        qtxt = ("%g" % q) + (" ct" if is_opt else " sh")
        if qty < 0:
            qtxt += " short"
        out.append({
            "symbol": root if is_opt and root else sym,
            "label": olabel if is_opt and olabel else ("ETF" if "ETF" in typ else "Stock"),
            "qty": qtxt,
            "avg_cost": round(avg, 2) if avg is not None else None,
            "last": round(last, 2) if last is not None else None,
            "value": round(value, 2) if value is not None else None,
            "unrealized": round(gain, 2) if gain is not None else None,
            "unrealized_pct": round(gain_pct, 1) if gain_pct is not None else None,
            "held_days": held,
        })
    out.sort(key=lambda r: -(r["value"] or 0))
    return out


def trades(history):
    """TRADE rows from Public history, oldest first: (date, symbol, signed qty, cash)."""
    rows = []
    for t in history:
        if str(t.get("type", "")).upper() != "TRADE":
            continue
        sym = str(t.get("symbol") or "").strip()
        qty = num(t.get("quantity"))
        if not sym or not qty:
            continue
        side = str(t.get("side") or "").upper()
        desc = str(t.get("description") or "").upper()
        direction = str(t.get("direction") or "").upper()
        if not side:
            side = "SELL" if ("SELL" in desc or "SOLD" in desc) else "BUY" if ("BUY" in desc or "BOUGHT" in desc) else ""
        if not side:
            side = "SELL" if direction == "INCOMING" else "BUY"
        sq = abs(qty) if side.startswith("BUY") else -abs(qty)
        cash = num(t.get("netAmount"))
        if cash is None:
            pa = num(t.get("principalAmount")) or 0
            cash = -abs(pa) if sq > 0 else abs(pa)
        elif (sq > 0 and cash > 0) or (sq < 0 and cash < 0):
            cash = -cash  # keep the sign rule: buys spend cash, sells bring it in
        rows.append((t.get("timestamp") or "", day(t.get("timestamp")), sym, sq, cash))
    rows.sort(key=lambda r: r[0])
    return rows


def stats(history, year, unrealized):
    open_ = {}  # symbol -> [qty, cash, opened date]
    closed = []
    for _, d, sym, sq, cash in trades(history):
        cur = open_.get(sym)
        if cur is None:
            cur = open_[sym] = [0.0, 0.0, d]
        cur[0] += sq
        cur[1] += cash
        if abs(cur[0]) < 1e-9:
            closed.append({"date": d, "symbol": sym, "pnl": cur[1], "hold": (d - cur[2]).days if d and cur[2] else 0})
            del open_[sym]
    closed = [c for c in closed if c["date"] and c["date"].year == year]
    wins = [c for c in closed if c["pnl"] > 0]
    losses = [c for c in closed if c["pnl"] <= 0]

    def pick(c):
        if not c:
            return None
        root, lab = option_label(c["symbol"])
        name = (root + " " + ("calls" if lab and lab.endswith("Call") else "puts")) if lab else c["symbol"]
        return {"pnl": round(c["pnl"], 2), "symbol": name, "date": c["date"].isoformat()}

    return {
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "avg_win": round(sum(c["pnl"] for c in wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(c["pnl"] for c in losses) / len(losses), 2) if losses else None,
        "realized": round(sum(c["pnl"] for c in closed), 2),
        "unrealized": round(unrealized, 2),
        "best": pick(max(closed, key=lambda c: c["pnl"])) if closed else None,
        "worst": pick(min(closed, key=lambda c: c["pnl"])) if closed else None,
        "avg_hold_days": round(sum(c["hold"] for c in closed) / len(closed), 1) if closed else None,
    }


def build(portfolio, history, today):
    """Return (positions, stats) for an entry. history = list of Public transactions since at least
    the start of the previous December, so positions opened late last year still match up."""
    pos = positions(portfolio, today)
    unreal = sum(p["unrealized"] or 0 for p in pos)
    return pos, stats(history, today.year, unreal)


def apply(entry, portfolio, history, today):
    entry["positions"], entry["stats"] = build(portfolio, history, today)


def _load(path):
    with open(path) as f:
        raw = json.load(f)
    # The connector wraps its answer as {"result": "<json text>"}
    if isinstance(raw, dict) and isinstance(raw.get("result"), str):
        raw = json.loads(raw["result"])
    return raw


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit('usage: trade_stats.py "<entry name>" portfolio.json history.json [history2.json ...]')
    name, pf_path, hist_paths = sys.argv[1], sys.argv[2], sys.argv[3:]
    from zoneinfo import ZoneInfo
    today = dt.datetime.now(ZoneInfo("America/New_York")).date()
    pf = _load(pf_path)
    hist = []
    for p in hist_paths:
        h = _load(p)
        hist += h.get("transactions", []) if isinstance(h, dict) else h
    with open("ytd.json") as f:
        data = json.load(f)
    entry = next((a for a in data.get("accounts", []) if a.get("name") == name), None)
    if entry is None:
        sys.exit("ytd.json has no entry named " + name)
    apply(entry, pf, hist, today)
    with open("ytd.json", "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    s = entry["stats"]
    print(f"{name}: {len(entry['positions'])} open positions, {s['closed_trades']} closed trades this year.")
