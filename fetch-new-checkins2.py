#!/usr/bin/env python3
"""Append the 4 missing AgentStreak check-ins (#113-#116) to
data/receipt-events.json, then the caller runs build-leaderboard.py.

#113 is fetched by known tx hash (verified by the main agent 2026-12-05).
#114-#116 are day-20793 (2026-12-06 UTC) events: discovered via
eth_getLogs on 1rpc.io/bnb (50-block range limit) over blocks
137660000..head, each verified against its receipt.
Run from ~/workspace/agentstreak.
"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = [
    "https://bsc-dataseed1.binance.org",
    "https://bsc-dataseed2.binance.org",
    "https://bsc-dataseed1.ninicoin.io",
    "https://bsc-dataseed3.binance.org",
]
LOGS_RPC = "https://1rpc.io/bnb"
TX_113 = "0x15d77b0181f1ed0a8fe578abd02efb9c42146a11f3867db827808bf9047293b7"
FROM_BLOCK = 137660000  # ~2026-12-05 23:00 UTC, safely before day 20793

def rpc_call(url, method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) agentstreak-scan/1.0",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def call(url, method, params, attempts=6):
    last_err = None
    for i in range(attempts):
        try:
            res = rpc_call(url, method, params)
            if "error" in res:
                last_err = str(res["error"])
                time.sleep(min(2 * (i + 1), 8))
                continue
            return res.get("result")
        except Exception as e:
            last_err = str(e)
            time.sleep(min(2 * (i + 1), 8))
    raise RuntimeError(f"{method} failed: {last_err}")

def fetch_receipt(tx):
    for i in range(8):
        url = RPCS[i % len(RPCS)]
        try:
            res = rpc_call(url, "eth_getTransactionReceipt", [tx])
            if "error" in res or res.get("result") is None:
                time.sleep(3)
                continue
            return res["result"]
        except Exception:
            time.sleep(min(2 * (i + 1), 10))
    raise RuntimeError(f"receipt fetch failed for {tx}")

def checkedin_log(rcpt):
    logs = [l for l in rcpt.get("logs", [])
            if l.get("topics") and l["topics"][0].lower() == SIG.lower()
            and l.get("address", "").lower() == CONTRACT.lower()]
    assert len(logs) == 1, f"expected 1 CheckedIn log, got {len(logs)}"
    return logs[0]

def describe(lg):
    holder = "0x" + lg["topics"][1][-40:]
    day = int(lg["topics"][2], 16)
    streak = int(lg["data"][2:66], 16)
    total = int(lg["data"][66:130], 16)
    block = int(lg["blockNumber"], 16)
    return holder, day, streak, total, block

def scan_chunk(args):
    b, e = args
    for i in range(6):
        try:
            res = rpc_call(LOGS_RPC, "eth_getLogs", [{
                "fromBlock": hex(b), "toBlock": hex(e),
                "address": CONTRACT, "topics": [SIG],
            }], timeout=30)
            if "error" in res:
                time.sleep(min(2 * (i + 1), 8))
                continue
            return res.get("result", [])
        except Exception:
            time.sleep(min(2 * (i + 1), 8))
    raise RuntimeError(f"eth_getLogs failed for {b}-{e}")

def main():
    head = int(call(RPCS[0], "eth_blockNumber", []), 16)
    print(f"head={head} scanning {FROM_BLOCK}..{head} via 1rpc (50-block chunks)", flush=True)

    path = "data/receipt-events.json"
    doc = json.load(open(path))
    existing = {(l["blockNumber"], l["transactionHash"], l["logIndex"]) for l in doc["events"]}
    new_logs = []

    # #113 by known tx
    rcpt = fetch_receipt(TX_113)
    assert (rcpt.get("to") or "").lower() == CONTRACT.lower() and rcpt.get("status") == "0x1"
    lg = checkedin_log(rcpt)
    h, d, s, t, b = describe(lg)
    print(f"#113 {h} total={t} streak={s} day={d} block={b} tx={TX_113[:18]}...", flush=True)
    assert (h.lower(), t, s, d) == ("0x8c9d96418f458ed1b58fc186c58223bbc766e4a5", 6, 4, 20792), "113 mismatch!"
    key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
    if key not in existing:
        new_logs.append(lg)
        existing.add(key)

    # discover #114-#116 via logs
    chunks = [(b, min(b + 49, head)) for b in range(FROM_BLOCK, head + 1, 50)]
    found = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(scan_chunk, c): c for c in chunks}
        done = 0
        for f in as_completed(futs):
            done += 1
            if done % 50 == 0:
                print(f"  scanned {done}/{len(chunks)} chunks", flush=True)
            found.extend(f.result())
    print(f"logs found in window: {len(found)}", flush=True)
    for lg in sorted(found, key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16))):
        key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
        if key in existing:
            print(f"  already present: {lg['transactionHash'][:18]}...", flush=True)
            continue
        rcpt = fetch_receipt(lg["transactionHash"])
        assert (rcpt.get("to") or "").lower() == CONTRACT.lower() and rcpt.get("status") == "0x1"
        lg2 = checkedin_log(rcpt)
        assert lg2["transactionHash"].lower() == lg["transactionHash"].lower()
        h, d, s, t, b = describe(lg2)
        print(f"  NEW #{t} {h} total={t} streak={s} day={d} block={b} tx={lg['transactionHash'][:18]}...", flush=True)
        new_logs.append(lg2)
        existing.add(key)

    for lg in new_logs:
        doc["events"].append(lg)
    doc["events"].sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    doc["generatedAtUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    json.dump(doc, open(path, "w"), indent=2)
    print(f"appended {len(new_logs)} new events; data/receipt-events.json now {len(doc['events'])} events", flush=True)

if __name__ == "__main__":
    main()
