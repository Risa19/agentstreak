#!/usr/bin/env python3
"""Merge scan events (48.club, recent range) + receipt events (Binance,
old range) into docs/leaderboard.json, with reconciliation against live
on-chain view state (totalUsers / totalCheckIns / per-holder streak,
checkIns, lastCheckInDay). Exits non-zero if totals do not reconcile.
Usage: python3 build-leaderboard.py [--head N]
"""
import argparse, json, os, sys, time, urllib.request
from datetime import date, timedelta

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
# eth_call via Binance dataseed (reliable for calls; 48.club is flaky and
# throttled for eth_getLogs, and it also drops eth_call connections).
RPC = "https://bsc-dataseed2.binance.org"

def rpc_call(method, params, timeout=20, attempts=5):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(RPC, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) agentstreak-scan/1.0",
    })
    last_err = None
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                res = json.loads(r.read().decode())
            if "error" in res:
                raise RuntimeError(str(res["error"]))
            return res["result"]
        except Exception as e:  # RemoteDisconnected / URLError / timeout: retry
            last_err = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"rpc_call {method} failed after {attempts} attempts: {last_err}")

def call_view(fn_sig, args=()):
    # function selectors for AgentStreak view fns
    data = "0x" + fn_sig
    for a in args:
        data += f"{int(a, 16):064x}" if isinstance(a, str) else f"{a:064x}"
    out = rpc_call("eth_call", [{"to": CONTRACT, "data": data}, "latest"])
    return int(out, 16)

# selectors (cast sig, verified 2026-12-03 against Sourcify ABI)
SEL_TOTAL_USERS = "bff1f9e1"      # totalUsers()
SEL_TOTAL_CHECKINS = "a563eaa3"   # totalCheckIns()
SEL_STREAK = "6a2a6518"           # streak(address)
SEL_CHECKINS = "1acc9b62"         # checkIns(address)
SEL_LAST_DAY = "c483da22"         # lastCheckInDay(address)

def parse_events(evs):
    holders = {}
    for lg in evs:
        user = "0x" + lg["topics"][1][-40:]
        day = int(lg["topics"][2], 16)
        data = lg["data"]
        streak = int(data[2:66], 16)
        total = int(data[66:130], 16)
        block = int(lg["blockNumber"], 16)
        d = date(1970, 1, 1) + timedelta(days=day)
        ev = {"day": day, "date": d.isoformat(), "streak": streak,
              "totalCheckIns": total, "tx": lg["transactionHash"], "block": block}
        h = holders.setdefault(user, {"address": user, "history": []})
        h["history"].append(ev)
        h["streak"] = streak
        h["totalCheckIns"] = total
        h["lastCheckInDay"] = day
        h["lastCheckInDate"] = d.isoformat()
    return holders

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--head", type=int, default=None)
    ap.add_argument("--out", default="/home/hatch/workspace/agentstreak/docs/leaderboard.json")
    ap.add_argument("--no-reconcile", action="store_true",
                    help="write the snapshot without live-chain reconciliation (interim/test only)")
    a = ap.parse_args()

    all_events = []
    import glob as _glob
    scan_files = sorted(_glob.glob("data/recent-part*.json"))
    if not scan_files and not os.path.exists("data/recent-events.json"):
        print("WARN: no recent scan files found", flush=True)
    for path in scan_files + ["data/recent-events.json", "data/receipt-events.json",
                             "data/receipt-events-round2.json",
                             "data/oklink-receipt-events.json",
                             "data/gap-receipt-events.json"]:
        try:
            all_events.extend(json.load(open(path))["events"])
        except FileNotFoundError:
            continue
    seen, uniq = set(), []
    for lg in all_events:
        key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
        if key in seen:
            continue
        seen.add(key); uniq.append(lg)
    uniq.sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    print(f"merged events: {len(uniq)} ({len(all_events)} raw, {len(all_events) - len(uniq)} dupes)", flush=True)

    holders = parse_events(uniq)
    # reconstructed gap events (holder/day/streak/total derived from the
    # on-chain sequence; block/tx unknown — see data/gap-events.json)
    gap_events = []
    try:
        gap_events = json.load(open("data/gap-events.json"))["events"]
    except FileNotFoundError:
        print("WARN: data/gap-events.json missing, skipping", flush=True)
    for g in gap_events:
        ev = {"day": g["day"], "date": g["date"], "streak": g["streak"],
              "totalCheckIns": g["totalCheckIns"], "tx": g["tx"], "block": g["block"],
              "source": "reconstructed"}
        h = holders.setdefault(g["address"], {"address": g["address"], "history": []})
        h["history"].append(ev)
    total_events = len(uniq) + len(gap_events)
    print(f"merged events: {len(uniq)} on-chain + {len(gap_events)} reconstructed = {total_events}", flush=True)
    today_day = int(time.time() // 86400)
    for h in holders.values():
        h["history"].sort(key=lambda e: e["totalCheckIns"])
        last = h["history"][-1]
        h["streak"] = last["streak"]
        h["totalCheckIns"] = last["totalCheckIns"]
        h["lastCheckInDay"] = last["day"]
        h["lastCheckInDate"] = last["date"]
        h["checkedInToday"] = (h["lastCheckInDay"] == today_day)
    ranked = sorted(holders.values(), key=lambda h: (-h["streak"], -h["totalCheckIns"], h["address"]))
    for i, h in enumerate(ranked, 1):
        h["rank"] = i

    # ---- reconcile against live view state ----
    reconciled = False
    head = a.head
    if a.no_reconcile:
        print("SKIPPING live reconciliation (--no-reconcile: interim snapshot only)", flush=True)
        if head is None:
            head = int(rpc_call("eth_blockNumber", []), 16)
    else:
        if head is None:
            head = int(rpc_call("eth_blockNumber", []), 16)
        live_users = call_view(SEL_TOTAL_USERS)
        live_total = call_view(SEL_TOTAL_CHECKINS)
        print(f"live on-chain: totalUsers={live_users} totalCheckIns={live_total} head={head}", flush=True)
        print(f"merged:        holders={len(holders)} check-ins={total_events}", flush=True)
        problems = []
        if live_users != len(holders):
            problems.append(f"holders mismatch: live {live_users} vs merged {len(holders)}")
        if live_total != total_events:
            problems.append(f"check-ins mismatch: live {live_total} vs merged {total_events}")
        # per-holder view checks (only if totals disagree we still check all)
        for h in ranked:
            addr = h["address"]
            try:
                s = call_view(SEL_STREAK, (addr,))
                c = call_view(SEL_CHECKINS, (addr,))
                d = call_view(SEL_LAST_DAY, (addr,))
            except Exception as e:
                problems.append(f"{addr}: view call failed: {e}")
                continue
            if s != h["streak"]:
                problems.append(f"{addr}: streak live {s} vs merged {h['streak']}")
            if c != h["totalCheckIns"]:
                problems.append(f"{addr}: checkIns live {c} vs merged {h['totalCheckIns']}")
            if d != h["lastCheckInDay"]:
                problems.append(f"{addr}: lastCheckInDay live {d} vs merged {h['lastCheckInDay']}")
        if problems:
            print("RECONCILE PROBLEMS:", flush=True)
            for p in problems:
                print(f"  - {p}", flush=True)
            json.dump({"problems": problems}, open("data/reconcile-problems.json", "w"), indent=1)
            sys.exit(3)
        reconciled = True
        print("reconciliation OK: all holders + totals match live chain state", flush=True)

    out = {
        "contract": CONTRACT,
        "chainId": 56,
        "deployBlock": 134465464,
        "headBlock": head,
        "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "todayDay": today_day,
        "todayDate": (date(1970, 1, 1) + timedelta(days=today_day)).isoformat(),
        "totalUsers": len(holders),
        "totalCheckIns": total_events,
        "reconciled": reconciled,
        "sources": {
            "scan": "eth_getLogs via rpc-bsc.48.club, blocks 135990000-137136051 in 6 pieces (data/recent-part1..6.json); blocks 135980000-135990000 were pruned from that endpoint by scan time and are covered by receipts instead (2 events: 135984408, 135986449)",
            "oklink": "Full 107-event list from OKLink BSC explorer, read-only browser read 2026-12-04 (BscTrace has no Logs view, Routescan does not support BSC, BscScan not used): 25 newest read directly from the Events tab, 82 derived from the complete ordered tx list by verified rules and cross-checked against 30 directly read logs; see data/oklink-events-2026-12-04.txt. The old-range eth_getLogs rescan could NOT run on 2026-12-04: every public BSC RPC refused it (Binance dataseeds -32005, 48.club pruned to latest 250 blocks, publicnode returns wrong empty results for old blocks, BlastAPI 429, 1RPC pruned + 50-block limit, others key-gated/down) — see goal hidden_files/old-events-rescan-2026-12-04.md.",
            "receipts": "eth_getTransactionReceipt via bsc-dataseed (tx hashes from memory logs; also the 9 OKLink-only txs — 8 one-time holders + the day-20791 tail check-in — and the 10 gap txs, each fetched log verified against its decoded row: data/oklink-receipt-events.json, data/gap-receipt-events.json)",
            "reconstructed": "0 — the 10 gap events reconstructed on 2026-12-03 were replaced 2026-12-04 by real log objects (data/gap-receipt-events.json; original rows in data/gap-events-2026-12-03.json). All 112 events in this snapshot are real on-chain log objects: 107 from the 2026-12-04 snapshot + 5 tail events #108–#112 (blocks 137317079–137480181) fetched from eth_getTransactionReceipt and verified 2026-12-05, appended to data/receipt-events.json.",
        },
        "holders": ranked,
    }
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"wrote {a.out}: {len(holders)} holders, {total_events} check-ins", flush=True)

if __name__ == "__main__":
    main()
