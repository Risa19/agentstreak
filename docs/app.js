// AgentStreak frontend — ETHGlobal Agentic Markets build.
// Leaderboard + holder profiles render from docs/leaderboard.json (a snapshot
// of all on-chain CheckedIn events, rebuilt daily). A live refresh only
// fetches events after the snapshot's head block, so a flaky RPC can never
// blank the page — and if the ethers CDN itself fails, the snapshot still
// renders (live calls are gated behind ethersOK). ENS names come from
// docs/ens-names.json (address -> name); until names are issued the holder's
// short address is shown instead. A few Nov 21–24 events have no tx/block
// (their hashes were never recorded and public RPCs are pruned); they are
// marked "tx not recovered" and counted from the on-chain streak sequence.
const AGENT_ID = "0x60B9262456dE011F7d15a54CdD8c48bAaa8B022F";
const STREAK_ADDRESS = "0x2993602cb38eC33ff90AFcDdB3110Dd49A5C171B";
const DEPLOY_BLOCK = 134465464;
const BSC_CHAIN_ID = 56;
const PARENT_ENS = "agentstreak.eth";

const STREAK_ABI = [
  "function checkIn()",
  "function streak(address) view returns (uint256)",
  "function checkIns(address) view returns (uint256)",
  "function totalUsers() view returns (uint256)",
  "function totalCheckIns() view returns (uint256)",
  "function checkedInToday(address) view returns (bool)",
  "event CheckedIn(address indexed user, uint256 indexed day, uint256 streak, uint256 totalCheckIns)"
];
const ID_ABI = ["function balanceOf(address) view returns (uint256)"];

const $ = (id) => document.getElementById(id);
// Live chain reads are optional: the leaderboard renders from the snapshot
// even if the ethers CDN (or the RPC) is unreachable. ethersOK gates every
// live call below; nothing on the snapshot path touches ethers.
let provider = null, readContract = null, idContract = null, ethersOK = false;
try {
  if (typeof ethers !== "undefined") {
    provider = new ethers.JsonRpcProvider("https://bsc-dataseed1.binance.org");
    readContract = new ethers.Contract(STREAK_ADDRESS, STREAK_ABI, provider);
    idContract = new ethers.Contract(AGENT_ID, ID_ABI, provider);
    ethersOK = true;
  }
} catch (e) { /* live features stay off; the snapshot still renders */ }
const deployed = STREAK_ADDRESS !== "0x0000000000000000000000000000000000000000";

let signer = null;
let userAddr = null;
let snapshot = null;      // leaderboard.json contents
let ensNames = {};        // lowercase address -> ENS name
let ensStatus = "not-registered-yet";

function short(addr) { return addr.slice(0, 6) + "…" + addr.slice(-4); }
function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function holderName(addr) { return ensNames[addr.toLowerCase()] || null; }
function holderCell(h) {
  const name = holderName(h.address);
  const url = "./?holder=" + h.address;
  if (name) return `<a href="${url}"><span class="ens">${esc(name)}</span></a><br><span class="addr">${short(h.address)}</span>`;
  return `<a href="${url}">${short(h.address)}</a>`;
}
function todayBadge(h) {
  return h.checkedInToday ? '<span class="badge">✓ today</span>' : '<span class="badge miss">—</span>';
}

async function loadJSON(path) {
  try {
    const r = await fetch(path, { cache: "no-store" });
    if (!r.ok) return null;
    return await r.json();
  } catch (e) { return null; }
}

function sortHolders(list) {
  return list.slice().sort((a, b) => (b.streak - a.streak) || (b.totalCheckIns - a.totalCheckIns) || (a.address < b.address ? -1 : 1));
}

function renderLeaderboard() {
  if (!snapshot) return;
  const holders = sortHolders(snapshot.holders);
  holders.forEach((h, i) => { h.rank = i + 1; });
  const top = holders.slice(0, 10);
  $("leaderboardBody").innerHTML = top.map((h) => {
    const cls = (userAddr && h.address.toLowerCase() === userAddr.toLowerCase()) ? ' class="you"' : "";
    return `<tr${cls}><td>${h.rank}</td><td>${holderCell(h)}</td><td class="num"><b>${h.streak}</b></td><td class="num">${h.totalCheckIns}</td><td>${h.lastCheckInDate}</td><td>${todayBadge(h)}</td></tr>`;
  }).join("");
  const you = userAddr ? holders.find((h) => h.address.toLowerCase() === userAddr.toLowerCase()) : null;
  if (you && you.rank > 10) {
    $("youRowNote").innerHTML = `Your rank: <b>#${you.rank}</b> — streak ${you.streak}, ${you.totalCheckIns} check-ins. <a href="./?holder=${you.address}">View your profile</a>`;
  } else if (you) {
    $("youRowNote").textContent = "Your row is highlighted above.";
  } else {
    $("youRowNote").textContent = "";
  }
  $("snapshotNote").textContent = snapshot.reconciled === false
    ? `Partial snapshot up to block ${snapshot.headBlock.toLocaleString()} (${snapshot.generatedAtUtc.slice(0, 10)}): 8 early check-ins (19–27 Nov) still being recovered. Totals update live when the connection allows.`
    : `Snapshot of all on-chain check-ins up to block ${snapshot.headBlock.toLocaleString()} (${snapshot.generatedAtUtc.slice(0, 10)}). Updates live when the connection allows.`;
}

function renderRecent() {
  if (!snapshot) return;
  const all = [];
  for (const h of snapshot.holders) {
    for (const ev of h.history) all.push({ ...ev, address: h.address });
  }
  // Sort by day, then per-holder sequence (block is null for the few
  // reconstructed events, so it must not be the sort key).
  all.sort((a, b) => (b.day - a.day) || (b.totalCheckIns - a.totalCheckIns));
  const last = all.slice(0, 10);
  $("recent").innerHTML = last.length === 0
    ? "<li>No check-ins yet — be the first.</li>"
    : last.map((e) => {
        const name = holderName(e.address);
        const who = name ? esc(name) : short(e.address);
        return `<li><a href="./?holder=${e.address}">${who}</a> — streak ${e.streak} (${e.date})</li>`;
      }).join("");
}

function renderProfile(addr) {
  const card = $("profileCard");
  const h = snapshot ? snapshot.holders.find((x) => x.address.toLowerCase() === addr.toLowerCase()) : null;
  card.style.display = "block";
  const name = holderName(addr);
  $("profileName").textContent = name || short(addr);
  $("profileAddr").innerHTML = name
    ? `<code>${esc(addr)}</code> · ENS name <b>${esc(name)}</b> (Sepolia ENSv2, ${PARENT_ENS})`
    : `<code>${esc(addr)}</code> · ENS name not issued yet — this holder will get <code>holderNN.${PARENT_ENS}</code> on Sepolia`;
  if (!h) {
    $("profileStreak").textContent = "—";
    $("profileTotal").textContent = "—";
    $("profileLast").textContent = "—";
    $("profileToday").textContent = "This address has not checked in yet.";
    $("profileHistory").innerHTML = "<li>No check-ins on record.</li>";
    return;
  }
  $("profileStreak").textContent = h.streak;
  $("profileTotal").textContent = h.totalCheckIns;
  $("profileLast").textContent = h.lastCheckInDate;
  $("profileToday").innerHTML = h.checkedInToday
    ? '<span class="badge">✓ Checked in today</span>'
    : "Not checked in today yet.";
  const hist = h.history.slice().reverse();
  $("profileHistory").innerHTML = hist.map((ev) =>
    ev.tx
      ? `<li>${ev.date} — streak ${ev.streak} (check-in #${ev.totalCheckIns}) · <a href="https://bscscan.com/tx/${ev.tx}">tx</a></li>`
      : `<li>${ev.date} — streak ${ev.streak} (check-in #${ev.totalCheckIns}) · tx not recovered (see leaderboard.json sources)</li>`
  ).join("");
}

// Live totals (cheap view calls). Falls back to snapshot numbers on failure.
async function refreshTotals() {
  if (!ethersOK) {
    if (snapshot) {
      $("totalUsers").textContent = snapshot.totalUsers;
      $("totalCheckins").textContent = snapshot.totalCheckIns;
    }
    return;
  }
  try {
    const [users, total] = await Promise.all([readContract.totalUsers(), readContract.totalCheckIns()]);
    $("totalUsers").textContent = users.toString();
    $("totalCheckins").textContent = total.toString();
  } catch (e) {
    if (snapshot) {
      $("totalUsers").textContent = snapshot.totalUsers;
      $("totalCheckins").textContent = snapshot.totalCheckIns;
    }
  }
}

// Live delta: events after the snapshot head block only. Never blanks the page.
async function refreshLiveDelta() {
  if (!ethersOK || !snapshot) return;
  try {
    const head = await provider.getBlockNumber();
    if (head <= snapshot.headBlock) return;
    const events = await readContract.queryFilter(
      readContract.filters.CheckedIn(), snapshot.headBlock + 1, head
    );
    if (events.length === 0) return;
    for (const e of events) {
      const addr = e.args.user;
      const day = Number(e.args.day);
      const d = new Date(day * 86400000).toISOString().slice(0, 10);
      const ev = { day, date: d, streak: Number(e.args.streak), totalCheckIns: Number(e.args.totalCheckIns), tx: e.transactionHash, block: e.blockNumber };
      let h = snapshot.holders.find((x) => x.address.toLowerCase() === addr.toLowerCase());
      if (!h) {
        h = { address: addr, history: [], streak: 0, totalCheckIns: 0, lastCheckInDay: 0, lastCheckInDate: "", checkedInToday: false };
        snapshot.holders.push(h);
      }
      h.history.push(ev);
      h.streak = ev.streak; h.totalCheckIns = ev.totalCheckIns;
      h.lastCheckInDay = day; h.lastCheckInDate = d;
      h.checkedInToday = (day === snapshot.todayDay);
    }
    snapshot.holders = sortHolders(snapshot.holders);
    snapshot.totalUsers = snapshot.holders.length;
    snapshot.totalCheckIns = snapshot.holders.reduce((n, h) => n + h.history.length, 0);
    snapshot.headBlock = head;
    renderLeaderboard();
    renderRecent();
    const params = new URLSearchParams(location.search);
    if (params.get("holder")) renderProfile(params.get("holder"));
    await refreshTotals();
  } catch (e) { /* snapshot stays — silent */ }
}

async function refreshGlobal() {
  if (!deployed) {
    $("totalUsers").textContent = "—"; $("totalCheckins").textContent = "—";
    $("recent").innerHTML = "<li>Contract not deployed yet.</li>";
    $("leaderboardBody").innerHTML = '<tr><td colspan="6">Contract not deployed yet.</td></tr>';
    return;
  }
  snapshot = await loadJSON("leaderboard.json");
  const ens = await loadJSON("ens-names.json");
  if (ens && ens.names) { ensNames = ens.names; ensStatus = ens.status || ensStatus; }
  if (ensStatus === "registered" && ens && ens.parent) {
    $("ensStatus").innerHTML = `Every AgentStreak holder gets a human-readable name under <code>${esc(ens.parent)}</code> on Sepolia — resolving to their wallet, so agents can be found, verified and paid by name. Names are live on the leaderboard and profiles.`;
  }
  if (snapshot) {
    renderLeaderboard();
    renderRecent();
    const params = new URLSearchParams(location.search);
    if (params.get("holder")) renderProfile(params.get("holder"));
  } else if (!ethersOK) {
    // No snapshot and no wallet library: nothing live to build from.
    $("recent").innerHTML = "<li>Could not load on-chain data (snapshot missing, live library unavailable).</li>";
    $("leaderboardBody").innerHTML = '<tr><td colspan="6">Could not load on-chain data.</td></tr>';
  } else {
    // Fallback: build the leaderboard live from events (slow, rate-limit prone).
    try {
      const events = await readContract.queryFilter(readContract.filters.CheckedIn(), DEPLOY_BLOCK);
      const map = {};
      for (const e of events) {
        const addr = e.args.user;
        const day = Number(e.args.day);
        const d = new Date(day * 86400000).toISOString().slice(0, 10);
        const ev = { day, date: d, streak: Number(e.args.streak), totalCheckIns: Number(e.args.totalCheckIns), tx: e.transactionHash, block: e.blockNumber };
        (map[addr] = map[addr] || { address: addr, history: [] }).history.push(ev);
        map[addr].streak = ev.streak; map[addr].totalCheckIns = ev.totalCheckIns;
        map[addr].lastCheckInDay = day; map[addr].lastCheckInDate = d;
        map[addr].checkedInToday = (day === Math.floor(Date.now() / 86400000));
      }
      snapshot = { holders: sortHolders(Object.values(map)), headBlock: await provider.getBlockNumber(), generatedAtUtc: new Date().toISOString(), todayDay: Math.floor(Date.now() / 86400000), totalUsers: Object.keys(map).length, totalCheckIns: events.length };
      renderLeaderboard();
      renderRecent();
      const params = new URLSearchParams(location.search);
      if (params.get("holder")) renderProfile(params.get("holder"));
    } catch (err) {
      $("recent").innerHTML = "<li>Could not load on-chain data.</li>";
      $("leaderboardBody").innerHTML = '<tr><td colspan="6">Could not load on-chain data.</td></tr>';
    }
  }
  await refreshTotals();
  await refreshLiveDelta();
}

async function refreshUser() {
  if (!userAddr || !deployed) return;
  try {
    const [hasId, streak, mine, done] = await Promise.all([
      idContract.balanceOf(userAddr),
      readContract.streak(userAddr),
      readContract.checkIns(userAddr),
      readContract.checkedInToday(userAddr)
    ]);
    $("hasId").textContent = hasId > 0n ? "Yes ✓" : "No — claim one in the Binance app first";
    $("streak").textContent = streak.toString();
    $("myTotal").textContent = mine.toString();
    const btn = $("checkinBtn");
    btn.disabled = !(hasId > 0n) || done;
    btn.textContent = done ? "Already checked in today ✓" : "Check in today";
    renderLeaderboard();
  } catch (err) { $("status").textContent = "Could not read your status: " + err.message; }
}

$("connectBtn").addEventListener("click", async () => {
  if (!ethersOK) { $("status").textContent = "Wallet library failed to load (CDN unreachable). Check your connection and reload the page."; return; }
  if (!window.ethereum) { $("status").textContent = "No wallet found. Install MetaMask, OKX Wallet, or the Binance Wallet extension."; return; }
  try {
    const web3 = new ethers.BrowserProvider(window.ethereum);
    const net = await web3.getNetwork();
    if (Number(net.chainId) !== BSC_CHAIN_ID) {
      try {
        await window.ethereum.request({ method: "wallet_switchEthereumChain", params: [{ chainId: "0x38" }] });
      } catch (e) {
        await window.ethereum.request({ method: "wallet_addEthereumChain", params: [{
          chainId: "0x38", chainName: "BNB Smart Chain",
          rpcUrls: ["https://bsc-dataseed1.binance.org"],
          nativeCurrency: { name: "BNB", symbol: "BNB", decimals: 18 },
          blockExplorerUrls: ["https://bscscan.com"]
        }] });
      }
    }
    signer = await web3.getSigner();
    userAddr = await signer.getAddress();
    $("addr").textContent = userAddr;
    $("account").style.display = "block";
    $("status").textContent = "Connected.";
    $("connectBtn").textContent = "Connected: " + short(userAddr);
    await refreshUser();
  } catch (err) { $("status").textContent = "Connection failed: " + err.message; }
});

$("checkinBtn").addEventListener("click", async () => {
  if (!signer || !ethersOK) return;
  const btn = $("checkinBtn");
  btn.disabled = true;
  $("status").textContent = "Confirm the check-in in your wallet…";
  try {
    const c = new ethers.Contract(STREAK_ADDRESS, STREAK_ABI, signer);
    const tx = await c.checkIn();
    $("status").textContent = "Transaction sent: " + tx.hash + " — waiting for confirmation…";
    await tx.wait();
    $("status").textContent = "Checked in! 🔥";
    await refreshUser();
    await refreshGlobal();
  } catch (err) {
    $("status").textContent = "Check-in failed: " + (err.reason || err.message);
    btn.disabled = false;
  }
});

$("contractAddr").textContent = deployed ? STREAK_ADDRESS : "deploying soon";
refreshGlobal();
