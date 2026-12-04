#!/usr/bin/env python3
"""Fetch eth_getTransactionReceipt for the 9 txs the OKLink event list proved
are missing from the merged set (8 one-time holders, days 20777-20778, plus
the day-20791 tail check-in by 0x596a...). eth_getTransactionReceipt works on
Binance dataseed even while eth_getLogs is throttled (-32005).
Reads tx list from data/oklink-events-2026-12-04.txt, diffs against the
already-merged on-chain + gap events, fetches only the missing ones, and
writes their real CheckedIn log objects to data/oklink-receipt-events.json.
Each fetched log is verified against the OKLink decoded row (holder/day/
streak/total/block); any mismatch aborts with a non-zero exit.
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
import glob as _glob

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
    okl = {}
    for line in open("data/oklink-events-2026-12-04.txt"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        b, tx, h, d, s, t = [x.strip() for x in line.split("|")]
        okl[tx.lower()] = {"block": int(b), "holder": h.lower(), "day": int(d),
                           "streak": int(s), "total": int(t)}
    known_txs = set()
    for f in sorted(_glob.glob("data/recent-part*.json")) + [
            "data/recent-events.json", "data/receipt-events.json",
            "data/receipt-events-round2.json"]:
        try:
            for lg in json.load(open(f))["events"]:
                known_txs.add(lg["transactionHash"].lower())
        except FileNotFoundError:
            continue
    gap = json.load(open("data/gap-events.json"))["events"]
    gap_keys = {(g["address"].lower(), g["day"], g["streak"], g["totalCheckIns"]) for g in gap}
    missing = {tx: row for tx, row in okl.items()
               if tx not in known_txs
               and (row["holder"], row["day"], row["streak"], row["total"]) not in gap_keys}
    print(f"OKLink events: {len(okl)}, missing: {len(missing)}", flush=True)
    events, problems = [], []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fetch_receipt, tx): tx for tx in missing}
        for f in as_completed(futs):
            tx, rcpt, err = f.result()
            row = missing[tx]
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
                problems.append(f"{tx}: log disagrees with OKLink row: "
                                f"{holder} day {day} streak {streak} total {total} block {block}")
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
    with open("data/oklink-receipt-events.json", "w") as fh:
        json.dump({"contract": CONTRACT,
                   "source": "OKLink event list 2026-12-04 + eth_getTransactionReceipt via bsc-dataseed",
                   "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "events": events}, fh, indent=2)
    print(f"wrote data/oklink-receipt-events.json: {len(events)} verified log objects", flush=True)

if __name__ == "__main__":
    main()
