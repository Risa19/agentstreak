#!/usr/bin/env python3
"""Append the 4 missing AgentStreak check-ins (#113-#116) to
data/receipt-events.json, each verified via its receipt against the
expected holder/day/streak/totalCheckIns/block.

Tx hashes:
- #113 from the main agent's own cast verification 2026-12-05.
- #114-#116 from the agentstreak-checkin-watch run 2026-12-06 08:20 WIB
  (targeted backward scan; find-checkin.sh full scan was SIGTERM-killed).
Run from ~/workspace/agentstreak, then run build-leaderboard.py.
"""
import json, sys, time, urllib.request

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = [
    "https://bsc-dataseed1.binance.org",
    "https://bsc-dataseed2.binance.org",
    "https://bsc-dataseed1.ninicoin.io",
    "https://bsc-dataseed3.binance.org",
]

# (global #, holder, per-holder totalCheckIns, streak, day, block or None, tx)
EXPECTED = [
    (113, "0x8c9d96418f458ed1b58fc186c58223bbc766e4a5", 6, 4, 20792, 137514670,
     "0x15d77b0181f1ed0a8fe578abd02efb9c42146a11f3867db827808bf9047293b7"),
    (114, "0x596ab19efd12f236a1a5923c3e20873b019971f5", 16, 16, 20793, None,
     "0xb0edacd3a13575cef554f122589d661df23bfe54f1ba0f89166851c1b42c1aac"),
    (115, "0x576f5d01f32ad6aa68c9fecd86e12cac3c437fa5", 2, 2, 20793, None,
     "0x8736273f474d64153f95cea64df85a7dfb6af7f4518c39802f0995e17bd0d9c3"),
    (116, "0x61d49bc21e6e496d75ae6b6cb64772f0cecadce4", 17, 17, 20793, None,
     "0x7e871d7d2bce4dc7024a4e8135ec1a4155ce4158781ccde3508e3bc273b940a1"),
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
    for num, holder, total, streak, day, block, tx in EXPECTED:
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
        ok = (got_holder.lower() == holder.lower() and got_total == total
              and got_streak == streak and got_day == day
              and (block is None or got_block == block))
        print(f"#{num} {got_holder} total={got_total} streak={got_streak} day={got_day} "
              f"block={got_block} tx={tx[:18]}... {'OK' if ok else 'MISMATCH!'}", flush=True)
        if not ok:
            print(f"  expected holder={holder} total={total} streak={streak} day={day} block={block}", flush=True)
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
    doc["source"] = ("eth_getTransactionReceipt via bsc-dataseed; 4 tail events "
                     "2026-12-06 (#113-#116) appended, each verified vs expected holder/total/streak/day/block")
    json.dump(doc, open(path, "w"), indent=2)
    print(f"appended {added} new events; data/receipt-events.json now {len(doc['events'])} events", flush=True)

if __name__ == "__main__":
    main()
