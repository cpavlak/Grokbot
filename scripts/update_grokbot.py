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
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

API = "https://api.public.com"
NAME = "Grokbot"
FEED = "public-v2"
TZ = ZoneInfo("America/Phoenix")
# NYSE full-day closures
HOLIDAYS = {
    "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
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
        fail(f"Public API returned HTTP {e.code} for {path.split('/')[2] if path.count('/') > 2 else 'request'}")
    except Exception as e:  # network
        fail(f"Public API request failed ({type(e).__name__})")


def main():
    secret = os.environ.get("PUBLIC_API_SECRET", "").strip()
    account = os.environ.get("PUBLIC_ACCOUNT_ID", "").strip()
    if not secret or not account:
        fail("Missing PUBLIC_API_SECRET or PUBLIC_ACCOUNT_ID secret")

    now = dt.datetime.now(TZ)
    today = now.date().isoformat()
    if now.weekday() >= 5 or today in HOLIDAYS:
        print("Market closed today, nothing to do.")
        return

    token = call("POST", "/userapiauthservice/personal/access-tokens",
                 body={"secret": secret, "validityInMinutes": 5}).get("accessToken")
    if not token:
        fail("No access token returned")

    acct_path = "/userapigateway/trading/" + urllib.parse.quote(account, safe="")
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
        query = {"start": start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "end": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "pageSize": 100}
        net_dep = 0.0
        while True:
            hist = call("GET", acct_path + "/history", token, query=query)
            for t in hist.get("transactions", []):
                if t.get("type") == "MONEY_MOVEMENT" and t.get("subType") in ("DEPOSIT", "WITHDRAWAL"):
                    net_dep += float(t.get("netAmount") or 0)
            if not hist.get("nextToken"):
                break
            query["nextToken"] = hist["nextToken"]
        net_dep = round(net_dep, 2)

        base = last_value + net_dep
        if base > 0 and abs(value - base) / base > MAX_MOVE:
            fail("Grokbot value moved more than 20% today with no matching deposit or withdrawal. "
                 "Not published; check the account.")

    if net_dep:
        entry["start_value"] = round(float(entry.get("start_value") or 0) + net_dep, 2)
        # Shift earlier closes by the same amount so the chart shows no fake jump.
        entry["history"] = [[d, round(v + net_dep, 2)] for d, v in entry.get("history", [])]

    hist = [h for h in entry.get("history", []) if h[0] != today]
    if today[:4] != (hist[-1][0][:4] if hist else today[:4]):
        # First close of a new year: restart the year.
        entry["start_value"], entry["start_date"], hist = value, today, []
    entry["history"] = hist + [[today, value]]
    entry["account_value"] = value
    entry["as_of"] = today
    entry["feed"] = FEED
    data["as_of"] = max(data.get("as_of") or today, today)

    with open(path, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    print("Grokbot entry updated.")


if __name__ == "__main__":
    main()
