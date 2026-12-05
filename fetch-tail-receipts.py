#!/usr/bin/env python3
"""Fetch the 5 new AgentStreak check-in receipts (blocks > 137312222),
verify each against expected holder/check-in/streak/block, and append the
raw CheckedIn log objects to data/receipt-events.json (deduped).
"""
import json, sys, time, urllib.request
from datetime import date, timedelta

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = [
    "https://bsc-dataseed1.binance.org",
    "https://bsc-dataseed2.binance.org",
    "https://bsc-dataseed1.ninicoin.io",
    "https://bsc-dataseed3.binance.org",
]

# (expected check-in #, holder, total, streak, block or None)
EXPECTED = [
    (108, "0x8c9d96418f458ed1b58fc186c58223bbc766e4a5", 5, 3, 137317079,
     "0xcd38a62509176133735f6a10481ed43a980a7489f2b5b6d8133ca3f04874f9af"),
    (109, "0x61d49bc21e6e496d75ae6b6cb64772f0cecadce4", 15, 15, 137326302,
     "0xf18a6072bd9ac26dfe09f50e647a0c6cb7c4481199546d6bb8b7c5bbef7064d3"),
    (110, "0x596ab19efd12f236a1a5923c3e20873b019971f5", 15, 15, 137475209,
     "0x58f6591120af400f02bcaaaeed85113d38689d4e10c297b20493281b679fb4bc"),
    (111, "0x61d49bc21e6e496d75ae6b6cb64772f0cecadce4", 16, 16, None,
     "0x18d1723f777f7c3ad348bb525d230a9edbb6cd92055f1922ebe16999b7ba503d"),
    (112, "0x576f5d01f32ad6aa68c9fecd86e12cac3c437fa5", 1, 1, 137476793,
     "0xdf3aa78badec19814203877bd197b4f577a2b3dcc2c988114eaa7fd6ad1fefda"),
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
    for attempt in range(8):
        url = RPCS[attempt % len(RPCS)]
        try:
            res = rpc_call(url, "eth_getTransactionReceipt", [tx])
            if "error" in res:
                last_err = str(res["error"])
                time.sleep(min(2 * (attempt + 1), 10))
                continue
            if res.get("result") is None:
                last_err = "receipt null"
                time.sleep(3)
                continue
            return res["result"]
        except Exception as e:
            last_err = str(e)
            time.sleep(min(2 * (attempt + 1), 10))
    raise RuntimeError(f"receipt fetch failed for {tx}: {last_err}")

def main():
    new_logs = []
    for num, holder, total, streak, block, tx in EXPECTED:
        rcpt = fetch_receipt(tx)
        assert (rcpt.get("to") or "").lower() == CONTRACT.lower(), f"#{num}: to mismatch {rcpt.get('to')}"
        assert rcpt.get("status") == "0x1", f"#{num}: status {rcpt.get('status')}"
        logs = [l for l in rcpt.get("logs", [])
                if l.get("topics") and l["topics"][0].lower() == SIG.lower()
                and l.get("address", "").lower() == CONTRACT.lower()]
        assert len(logs) == 1, f"#{num}: expected 1 CheckedIn log, got {len(logs)}"
        lg = logs[0]
        got_holder = "0x" + lg["topics"][1][-40:]
        got_day = int(lg["topics"][2], 16)
        got_streak = int(lg["data"][2:66], 16)
        got_total = int(lg["data"][66:130], 16)
        got_block = int(lg["blockNumber"], 16)
        d = (date(1970, 1, 1) + timedelta(days=got_day)).isoformat()
        ok = (got_holder.lower() == holder.lower() and got_total == total
              and got_streak == streak and (block is None or got_block == block))
        print(f"#{num} {got_holder} total={got_total} streak={got_streak} day={got_day} ({d}) "
              f"block={got_block} tx={tx[:18]}... {'OK' if ok else 'MISMATCH!'}", flush=True)
        if not ok:
            print(f"  expected holder={holder} total={total} streak={streak} block={block}", flush=True)
            sys.exit(2)
        new_logs.append(lg)

    path = "data/receipt-events.json"
    doc = json.load(open(path))
    existing = {(l["blockNumber"], l["transactionHash"], l["logIndex"]) for l in doc["events"]}
    added = 0
    for lg in new_logs:
        key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
        if key in existing:
            print(f"  already present: {lg['transactionHash'][:18]}...", flush=True)
            continue
        doc["events"].append(lg)
        existing.add(key)
        added += 1
    doc["events"].sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    doc["generatedAtUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc["source"] = ("eth_getTransactionReceipt via bsc-dataseed; 5 tail events "
                     "2026-12-05 (#108-#112) appended, each verified vs expected holder/total/streak/block")
    json.dump(doc, open(path, "w"), indent=2)
    print(f"appended {added} new events; data/receipt-events.json now {len(doc['events'])} events", flush=True)

if __name__ == "__main__":
    main()
