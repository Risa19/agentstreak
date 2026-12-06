#!/usr/bin/env python3
"""Discover new AgentStreak CheckedIn events after the last merged block
(137514670, #113) via eth_getLogs in chunks, verify each via its receipt,
and append the raw CheckedIn log objects to data/receipt-events.json.

Run from ~/workspace/agentstreak. Modelled on fetch-tail-receipts.py;
this one discovers tx hashes instead of hardcoding them.
"""
import json, sys, time, urllib.request

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = [
    "https://bsc-dataseed1.binance.org",
    "https://bsc-dataseed2.binance.org",
    "https://bsc-dataseed1.ninicoin.io",
    "https://bsc-dataseed3.binance.org",
    "https://bsc-dataseed4.binance.org",
]
FROM_BLOCK = 137514670  # #113 (monkeyy) block; inclusive re-scan is deduped

def rpc_call(url, method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) agentstreak-scan/1.0",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def call(method, params, attempts=6):
    last_err = None
    for i in range(attempts):
        url = RPCS[i % len(RPCS)]
        try:
            res = rpc_call(url, method, params)
            if "error" in res:
                last_err = str(res["error"])
                time.sleep(min(2 * (i + 1), 10))
                continue
            return res.get("result")
        except Exception as e:
            last_err = str(e)
            time.sleep(min(2 * (i + 1), 10))
    raise RuntimeError(f"{method} failed: {last_err}")

def main():
    head = int(call("eth_blockNumber", []), 16)
    print(f"head={head} scanning {FROM_BLOCK}..{head}", flush=True)
    found = []
    step = 5000
    b = FROM_BLOCK
    while b <= head:
        e = min(b + step - 1, head)
        logs = call("eth_getLogs", [{
            "fromBlock": hex(b), "toBlock": hex(e),
            "address": CONTRACT, "topics": [SIG],
        }])
        print(f"  blocks {b}-{e}: {len(logs)} CheckedIn logs", flush=True)
        found.extend(logs)
        b = e + 1
    print(f"total logs found: {len(found)}", flush=True)

    path = "data/receipt-events.json"
    doc = json.load(open(path))
    existing = {(l["blockNumber"], l["transactionHash"], l["logIndex"]) for l in doc["events"]}
    added = 0
    for lg in found:
        key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
        if key in existing:
            print(f"  already present: {lg['transactionHash'][:18]}... block {int(lg['blockNumber'],16)}", flush=True)
            continue
        # verify via receipt: exactly one CheckedIn log, contract + status ok
        rcpt = call("eth_getTransactionReceipt", [lg["transactionHash"]])
        assert rcpt is not None, f"receipt null for {lg['transactionHash']}"
        assert (rcpt.get("to") or "").lower() == CONTRACT.lower(), "to mismatch"
        assert rcpt.get("status") == "0x1", "status not 1"
        rlogs = [l for l in rcpt.get("logs", [])
                 if l.get("topics") and l["topics"][0].lower() == SIG.lower()
                 and l.get("address", "").lower() == CONTRACT.lower()]
        assert len(rlogs) == 1, f"expected 1 CheckedIn log, got {len(rlogs)}"
        holder = "0x" + lg["topics"][1][-40:]
        day = int(lg["topics"][2], 16)
        streak = int(lg["data"][2:66], 16)
        total = int(lg["data"][66:130], 16)
        block = int(lg["blockNumber"], 16)
        print(f"  NEW #{total} {holder} total={total} streak={streak} day={day} "
              f"block={block} tx={lg['transactionHash'][:18]}...", flush=True)
        doc["events"].append(lg)
        existing.add(key)
        added += 1
    doc["events"].sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    doc["generatedAtUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    json.dump(doc, open(path, "w"), indent=2)
    print(f"appended {added} new events; data/receipt-events.json now {len(doc['events'])} events", flush=True)

if __name__ == "__main__":
    main()
