#!/usr/bin/env python3
"""Full CheckedIn event scan for AgentStreak -> docs/leaderboard.json.

Parallel chunked eth_getLogs across rotating BSC RPC endpoints, with retries.
Stdlib only. Safe to re-run: output is deterministic from on-chain events.
Usage: python3 scan-full.py [--head N] [--chunk 5000] [--workers 8]
"""
import argparse, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta, timezone

CONTRACT = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B"
DEPLOY_BLOCK = 134465464
EVENT_SIG = "0x7e4c1be4a7f9736334ae1a21a54b75fe0b8ac49d1c72b89a21ec4802d4f6fabb"
RPCS = os.environ.get(
    "AGENTSTREAK_RPCS",
    "https://rpc-bsc.48.club,https://bsc-rpc.publicnode.com",
).split(",")
MIN_CHUNK = 250  # bisection floor on "limit exceeded"

def rpc_call(url, method, params, timeout=None):
    if timeout is None:
        timeout = int(os.environ.get("AGENTSTREAK_TIMEOUT", "15"))
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def get_head():
    last_err = None
    for attempt in range(6):
        for url in RPCS:
            try:
                res = rpc_call(url, "eth_blockNumber", [])
                return int(res["result"], 16), url
            except Exception as e:
                last_err = e
                continue
        time.sleep(5)
    raise SystemExit(f"RPC_ERROR: could not read current block number: {last_err}")

def fetch_range(frm, to, chunk_id, depth=0):
    """Fetch one range; on a limit error, bisect and recurse. Returns
    (logs, error-or-None)."""
    last_err = None
    for attempt in range(8):
        url = RPCS[(chunk_id + attempt) % len(RPCS)]
        try:
            res = rpc_call(url, "eth_getLogs", [{
                "fromBlock": hex(frm), "toBlock": hex(to),
                "address": CONTRACT, "topics": [EVENT_SIG],
            }], timeout=int(os.environ.get("AGENTSTREAK_TIMEOUT", "60")))
            if "error" in res:
                err = res["error"]
                msg = str(err)
                low = msg.lower()
                code = err.get("code") if isinstance(err, dict) else None
                # -32005 / rate-limit: rotate endpoints + back off, NEVER
                # bisect (bisecting a rate limit multiplies requests and
                # makes the throttle worse).
                rate_limited = (
                    code == -32005 or code == 429
                    or "exceeding request limit" in low
                    or "rate limit" in low or "too many requests" in low
                )
                range_limited = (not rate_limited) and any(
                    s in low for s in ("block range", "range too large",
                                       "query exceeds", "exceeds the maximum",
                                       "too many blocks", "limit of ",
                                       "exceeds the limit"))
                if range_limited and (to - frm) > MIN_CHUNK and depth < 6:
                    mid = (frm + to) // 2
                    l1, e1 = fetch_range(frm, mid, chunk_id, depth + 1)
                    if e1:
                        return None, e1
                    l2, e2 = fetch_range(mid + 1, to, chunk_id + 1, depth + 1)
                    if e2:
                        return None, e2
                    return l1 + l2, None
                last_err = msg
                time.sleep(min(2 * (attempt + 1), 8))
                continue
            return res.get("result", []), None
        except Exception as e:
            last_err = str(e)
            time.sleep(min(2 * (attempt + 1), 8))
    return None, last_err

def fetch_chunk(args):
    frm, to, chunk_id = args
    logs, err = fetch_range(frm, to, chunk_id)
    return (frm, to, logs, err)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--head", type=int, default=None)
    ap.add_argument("--from", dest="from_block", type=int, default=None)
    ap.add_argument("--chunk", type=int, default=4000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=None)
    ap.add_argument("--events-out", default=None)
    a = ap.parse_args()

    start_block = a.from_block if a.from_block is not None else DEPLOY_BLOCK
    head, head_rpc = get_head() if a.head is None else (a.head, "cli")
    print(f"head={head} (via {head_rpc}) range={start_block}-{head} chunk={a.chunk}", flush=True)

    chunks = []
    s = start_block
    cid = 0
    while s <= head:
        e = min(s + a.chunk - 1, head)
        chunks.append((s, e, cid)); cid += 1
        s = e + 1
    print(f"{len(chunks)} chunks", flush=True)

    # Checkpoint / resume: events are saved incrementally so a reboot or a
    # failed run never loses completed chunks. The checkpoint records which
    # chunk ids are done; a re-run with the same --from/--head/--chunk and
    # --events-out resumes from it.
    ckpt_path = (a.events_out + ".checkpoint") if a.events_out else None
    logs, failed = [], []
    done_ids = set()
    if ckpt_path:
        try:
            ck = json.load(open(ckpt_path))
            if (ck.get("fromBlock") == start_block and ck.get("headBlock") == head
                    and ck.get("chunk") == a.chunk):
                logs = ck.get("events", [])
                done_ids = set(ck.get("doneChunkIds", []))
                print(f"resumed checkpoint: {len(done_ids)} chunks already done, "
                      f"{len(logs)} events kept", flush=True)
            else:
                print("checkpoint range mismatch, ignoring it", flush=True)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"checkpoint unreadable ({e}), starting fresh", flush=True)
    chunks = [c for c in chunks if c[2] not in done_ids]
    print(f"{len(chunks)} chunks remaining", flush=True)

    def write_ckpt():
        if not ckpt_path:
            return
        tmp = ckpt_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"contract": CONTRACT, "fromBlock": start_block, "headBlock": head,
                       "chunk": a.chunk,
                       "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "doneChunkIds": sorted(done_ids), "events": logs}, fh)
        os.replace(tmp, ckpt_path)

    done = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(fetch_chunk, c): c for c in chunks}
        for f in as_completed(futs):
            frm, to, res, err = f.result()
            done += 1
            if err:
                failed.append((frm, to, err))
            else:
                logs.extend(res)
                done_ids.add(futs[f][2])
            if done % 25 == 0:
                print(f"  {done}/{len(chunks)} chunks, {len(logs)} events, {len(failed)} failed", flush=True)
                write_ckpt()

    print(f"chunks done: {len(chunks)}, failed: {len(failed)}", flush=True)
    for frm, to, err in failed:
        print(f"  FAILED {frm}-{to}: {err[:160]}", flush=True)
    if failed:
        failed_path = (a.events_out + ".failed") if a.events_out else "/tmp/agentstreak-scan-failed.json"
        with open(failed_path, "w") as fh:
            json.dump(failed, fh)
        write_ckpt()
        print(f"FAILED chunks recorded in {failed_path}; checkpoint kept — re-run to resume.", flush=True)
        sys.exit(2)

    # dedupe + sort
    seen, uniq = set(), []
    for lg in logs:
        key = (lg["blockNumber"], lg["transactionHash"], lg["logIndex"])
        if key in seen:
            continue
        seen.add(key); uniq.append(lg)
    uniq.sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    print(f"total events: {len(uniq)}", flush=True)

    if a.events_out:
        with open(a.events_out, "w") as fh:
            json.dump({"contract": CONTRACT, "fromBlock": start_block, "headBlock": head,
                       "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "events": uniq}, fh, indent=2)
        print(f"wrote {a.events_out}: {len(uniq)} raw events", flush=True)
        if ckpt_path:
            try:
                os.remove(ckpt_path)
            except FileNotFoundError:
                pass
        return

    today_day = int(time.time() // 86400)
    holders = {}
    for lg in uniq:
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
        h["checkedInToday"] = (day == today_day)

    ranked = sorted(holders.values(), key=lambda h: (-h["streak"], -h["totalCheckIns"], h["address"]))
    for i, h in enumerate(ranked, 1):
        h["rank"] = i

    out = {
        "contract": CONTRACT,
        "chainId": 56,
        "deployBlock": DEPLOY_BLOCK,
        "headBlock": head,
        "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "todayDay": today_day,
        "todayDate": (date(1970, 1, 1) + timedelta(days=today_day)).isoformat(),
        "totalUsers": len(holders),
        "totalCheckIns": len(uniq),
        "holders": ranked,
    }
    out_path = a.out or "/home/hatch/workspace/agentstreak/docs/leaderboard.json"
    with open(out_path, "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"wrote {out_path}: {len(holders)} holders, {len(uniq)} check-ins", flush=True)

if __name__ == "__main__":
    main()
