#!/usr/bin/env python3
"""Daily read-only update of the "Grokbot" entry in ytd.json from the new Public.com account.

Only GET requests for the portfolio and account history are made (plus the token exchange).
No order endpoints are called. The API secret and account ID come from GitHub secrets and are
never printed or written to any file. Only the "Grokbot" entry is touched; "Cody's account" is
updated by a separate run.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trade_stats  # noqa: E402

API = "https://api.public.com"
NAME = "Grokbot"
FEED = "public-v2"
TZ = ZoneInfo("America/Phoenix")
ET = ZoneInfo("America/New_York")
# NYSE full-day closures
HOLIDAYS = {
    "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
# NYSE 1:00 PM ET early closes
EARLY_CLOSE = {"2026-12-24", "2027-11-26"}
MAX_MOVE = 0.20  # a bigger one-day move without a deposit or withdrawal is held for a human


def fail(msg):
    # Messages never include the secret, the account ID or any amounts beyond what the page shows.
    print("::error::" + msg)
    sys.exit(1)


def call(method, path, token=None, body=None, query=None):
    url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "grokbot-page-updater")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        step = ("API key exchange (check PUBLIC_API_SECRET)" if "access-tokens" in path
                else "account list" if path.endswith("/trading/account")
                else "portfolio" if path.endswith("/portfolio/v2") else "history")
        fail(f"Public API returned HTTP {e.code} at the {step} step")
    except Exception as e:  # network
        fail(f"Public API request failed ({type(e).__name__})")


def history(acct_path, token, start, end):
    query = {"start": start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "end": end.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "pageSize": 100}
    out = []
    for _ in range(200):
        page = call("GET", acct_path + "/history", token, query=query)
        out += page.get("transactions", [])
        if not page.get("nextToken"):
            break
        query["nextToken"] = page["nextToken"]
    return out


def main():
    secret = os.environ.get("PUBLIC_API_SECRET", "").strip()
    account = os.environ.get("PUBLIC_ACCOUNT_ID", "").strip()
    if not secret:
        fail("Missing PUBLIC_API_SECRET secret")

    et = dt.datetime.now(ET)
    today = et.date().isoformat()
    if et.weekday() >= 5 or today in HOLIDAYS:
        print("Market closed today, nothing to do.")
        return
    # Read one minute after the close. The job is scheduled a little early because GitHub often
    # starts scheduled jobs late; wait here for up to 30 minutes, or skip a run that is far too early.
    close = (13, 0) if today in EARLY_CLOSE else (16, 0)
    target = et.replace(hour=close[0], minute=close[1] + 1, second=0, microsecond=0)
    if et < target:
        wait = (target - et).total_seconds()
        if wait > 30 * 60:
            print("Too early for today's close, skipping this run.")
            return
        print(f"Waiting {int(wait)}s for one minute after the close.")
        time.sleep(wait)
    now = dt.datetime.now(TZ)

    token = call("POST", "/userapiauthservice/personal/access-tokens",
                 body={"secret": secret, "validityInMinutes": 5}).get("accessToken")
    if not token:
        fail("No access token returned")

    # Match the saved account number against the accounts this key can see, ignoring "#",
    # spaces and letter case. If the key sees exactly one brokerage account, use that one.
    listed = call("GET", "/userapigateway/trading/account", token).get("accounts", [])
    want = "".join(ch for ch in account if ch.isalnum()).upper()
    match = [a for a in listed if str(a.get("accountId", "")).upper() == want]
    if not match:
        brokerage = [a for a in listed if a.get("accountType") == "BROKERAGE"]
        if len(brokerage) == 1:
            match = brokerage
            print("::warning::PUBLIC_ACCOUNT_ID did not match; using the key's only brokerage account.")
        else:
            fail(f"PUBLIC_ACCOUNT_ID does not match any of the {len(listed)} accounts this API key can see "
                 f"({len(brokerage)} brokerage). Re-enter it as shown in Public, letters and digits only.")
    acct_path = "/userapigateway/trading/" + urllib.parse.quote(str(match[0]["accountId"]), safe="")
    pf = call("GET", acct_path + "/portfolio/v2", token)
    try:
        value = round(float(pf["totalAccountValue"]), 2)
    except (KeyError, TypeError, ValueError):
        fail("Portfolio response had no totalAccountValue")

    path = "ytd.json"
    with open(path) as f:
        data = json.load(f)
    entry = next((a for a in data.get("accounts", []) if a.get("name") == NAME), None)
    if entry is None:
        fail("ytd.json has no Grokbot entry")

    last_value = float(entry.get("account_value") or 0)
    first_run = entry.get("feed") != FEED

    if first_run:
        # Carry the chart on from its last value: the new account's opening balance difference
        # is treated as a deposit (or withdrawal), not profit or loss.
        net_dep = round(value - last_value, 2)
    else:
        since = entry.get("as_of") or today
        start = dt.datetime.fromisoformat(since).replace(hour=14, minute=15, tzinfo=TZ)
        txs = history(acct_path, token, start, now)
        # A deposit can show in the balance a day or more before Public lists it in the history.
        # "pending" holds [date, amount] for money counted from the balance but not yet listed,
        # so it isn't counted a second time once it shows up. (Dates and amounts only, no IDs.)
        pend = [[d, float(v)] for d, v in entry.get("pending") or []
                if (dt.date.fromisoformat(today) - dt.date.fromisoformat(d)).days <= 14]
        net_dep = 0.0
        for t in txs:
            if t.get("type") == "MONEY_MOVEMENT" and t.get("subType") in ("DEPOSIT", "WITHDRAWAL"):
                amt = round(float(t.get("netAmount") or 0), 2)
                seen = next((q for q in pend if abs(q[1] - amt) < 0.005), None)
                if seen:
                    pend.remove(seen)
                else:
                    net_dep += amt
        # All cash with no trades since the last run: any change in value is money moved in or out.
        traded = any(t.get("type") == "TRADE" for t in txs)
        if not traded and not pf.get("positions") and not entry.get("positions"):
            gap = round(value - (last_value + net_dep), 2)
            if abs(gap) >= 1.0:
                net_dep += gap
                pend.append([today, gap])
        net_dep = round(net_dep, 2)
        if pend:
            entry["pending"] = pend
        else:
            entry.pop("pending", None)

        base = last_value + net_dep
        if base > 0 and abs(value - base) / base > MAX_MOVE:
            fail("Grokbot value moved more than 20% today with no matching deposit or withdrawal. "
                 "Not published; check the account.")

    if net_dep:
        entry["start_value"] = round(float(entry.get("start_value") or 0) + net_dep, 2)
        # Shift earlier closes by the same amount so the chart shows no fake jump.
        entry["history"] = [[d, round(v + net_dep, 2)] for d, v in entry.get("history", [])]

    hist = [h for h in entry.get("history", []) if h[0] != today]
    if hist and today[:4] != hist[-1][0][:4]:
        # First close of a new year: the year starts from last year's final close (already shifted
        # for any deposit above), so today's gain or loss counts toward the new year.
        entry["start_value"], entry["start_date"], hist = round(hist[-1][1], 2), today, []
        entry["flows"] = []
    if net_dep and not first_run:
        # Dated deposits (+) and withdrawals (-) this year, so the 2027 page can leave them out of the return.
        flows = {d: float(v) for d, v in entry.get("flows") or []}
        flows[today] = round(flows.get(today, 0.0) + net_dep, 2)
        entry["flows"] = sorted([d, v] for d, v in flows.items())
    entry["history"] = hist + [[today, value]]
    entry["account_value"] = value
    entry["as_of"] = today
    entry["feed"] = FEED

    # Open positions and this year's closed round trips (history from the entry's start date).
    et_today = dt.date.fromisoformat(today)
    sd = dt.date.fromisoformat(str(entry.get("start_date") or today)[:10])
    hist_start = dt.datetime(sd.year, sd.month, sd.day, tzinfo=ET)
    try:
        trade_stats.apply(entry, pf, history(acct_path, token, hist_start, now), et_today)
    except Exception as e:  # keep the value update even if the stats step trips on odd data
        print(f"::warning::Positions/trade stats not updated ({type(e).__name__}); account value still published.")
    data["as_of"] = max(data.get("as_of") or today, today)

    with open(path, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    print("Grokbot entry updated.")


if __name__ == "__main__":
    main()
