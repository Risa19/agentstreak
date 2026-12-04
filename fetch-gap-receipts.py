#!/usr/bin/env python3
"""Fetch eth_getTransactionReceipt for the 10 txs behind data/gap-events.json
(the reconstructed rows), so the leaderboard can use real log objects instead
of reconstructions. Verifies each fetched log against its gap row
(holder/day/streak/total) and against the OKLink list; writes the real logs
to data/gap-receipt-events.json. After this runs, data/gap-events.json can
be emptied (its rows are then covered by real logs).
"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = [
    "https://bsc-dataseed1.binance.org",
    "https://bsc-dataseed2.binance.org",
    "https://bsc-dataseed3.binance.org",
    "https://bsc-dataseed4.binance.org",
]

def rpc_call(url, method, params, timeout=20):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) agentstreak-scan/1.0",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def fetch_receipt(tx):
    last_err = None
    for attempt in range(6):
        url = RPCS[attempt % len(RPCS)]
        try:
            res = rpc_call(url, "eth_getTransactionReceipt", [tx])
            if "error" in res:
                last_err = str(res["error"])
                time.sleep(min(2 * (attempt + 1), 8))
                continue
            return tx, res.get("result"), None
        except Exception as e:
            last_err = str(e)
            time.sleep(min(2 * (attempt + 1), 8))
    return tx, None, last_err

def main():
    gap = json.load(open("data/gap-events.json"))["events"]
    okl = {}
    for line in open("data/oklink-events-2026-12-04.txt"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        b, tx, h, d, s, t = [x.strip() for x in line.split("|")]
        okl[(h.lower(), int(d), int(s), int(t))] = (tx.lower(), int(b))
    targets = {}
    for g in gap:
        key = (g["address"].lower(), g["day"], g["streak"], g["totalCheckIns"])
        if key not in okl:
            print(f"gap row has no OKLink tx: {g}", flush=True)
            sys.exit(1)
        targets[okl[key][0]] = {"holder": g["address"].lower(), "day": g["day"],
                                "streak": g["streak"], "total": g["totalCheckIns"],
                                "block": okl[key][1]}
    print(f"gap rows: {len(gap)}, txs to fetch: {len(targets)}", flush=True)
    events, problems = [], []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fetch_receipt, tx): tx for tx in targets}
        for f in as_completed(futs):
            tx, rcpt, err = f.result()
            row = targets[tx]
            if err or rcpt is None:
                problems.append(f"{tx}: receipt fetch failed: {err}")
                continue
            if (rcpt.get("to") or "").lower() != CONTRACT.lower() or rcpt.get("status") != "0x1":
                problems.append(f"{tx}: not a successful AgentStreak tx")
                continue
            logs = [l for l in rcpt.get("logs", [])
                    if l.get("topics", [None])[0] == SIG]
            if len(logs) != 1:
                problems.append(f"{tx}: expected 1 CheckedIn log, got {len(logs)}")
                continue
            lg = logs[0]
            holder = "0x" + lg["topics"][1][-40:]
            day = int(lg["topics"][2], 16)
            streak = int(lg["data"][2:66], 16)
            total = int(lg["data"][66:130], 16)
            block = int(lg["blockNumber"], 16)
            if (holder.lower(), day, streak, total, block) != (
                    row["holder"], row["day"], row["streak"], row["total"], row["block"]):
                problems.append(f"{tx}: log disagrees with gap row")
                continue
            events.append(lg)
            print(f"  verified {tx[:18]}... block {block} {holder} day {day} "
                  f"streak {streak} total {total}", flush=True)
    if problems:
        print("PROBLEMS:", flush=True)
        for p in problems:
            print(f"  - {p}", flush=True)
        sys.exit(1)
    events.sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    with open("data/gap-receipt-events.json", "w") as fh:
        json.dump({"contract": CONTRACT,
                   "source": "gap-events.json rows + eth_getTransactionReceipt via bsc-dataseed, 2026-12-04",
                   "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "events": events}, fh, indent=2)
    print(f"wrote data/gap-receipt-events.json: {len(events)} verified log objects", flush=True)

if __name__ == "__main__":
    main()
