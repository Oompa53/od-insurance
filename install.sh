#!/usr/bin/env bash
# OompaX's OD Insurance installer / updater (Deny / Send Xanax / Overdose X checks,
# owner search and reports, CSV export, and SQLite indexes).
# Writes the app files into ~/od-insurance (existing files backed up to *.bak, the database
# copied to backups/ before the in-place migration), optionally saves the owner's Torn API key to
# owner_key.txt (chmod 600), creates ./venv if missing, and installs Flask + gunicorn.
# Safe to run from any folder and safe to re-run.
set -euo pipefail
DIR="$HOME/od-insurance"
mkdir -p "$DIR"
cd "$DIR"
for f in index.html app.py requirements.txt gunicorn.conf.py Procfile railpack.json .python-version .gitignore .env.example README-DEPLOY.md; do
  if [ -f "$f" ]; then cp -p "$f" "$f.bak"; echo "Backed up $f -> $f.bak"; fi
done
if [ -f od_insurance_v2.db ]; then
  mkdir -p backups
  STAMP="$(date +%Y%m%d-%H%M%S)"
  cp -p od_insurance_v2.db "backups/od_insurance_v2.$STAMP.db"
  echo "Backed up od_insurance_v2.db -> backups/od_insurance_v2.$STAMP.db"
fi

cat > index.html <<'__OD_INSURANCE_EOF__'
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>OompaX's Torn City OD Insurance</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    body { background: #0f1117; color: #e2e8f0; font-family: system-ui, sans-serif; }
    .card { background: #1f2937; border: 1px solid #374151; }
    .btn { transition: all 0.15s; }
    .btn:hover { transform: translateY(-1px); }
  </style>
</head>
<body class="p-4 md:p-8 max-w-6xl mx-auto">

  <header class="text-center mb-10">
    <h1 class="text-4xl md:text-5xl font-bold text-sky-400">OompaX's Torn City OD Insurance</h1>
    <p class="text-lg mt-2 text-slate-300">Underwritten by: Torn City Property & Casualty (TCP&C)</p>
    <p class="text-xl font-semibold text-sky-300 mt-1">You take the drugs. We take the risk.</p>
  </header>

  <section class="card rounded-xl p-6 mb-8">
    <p class="text-lg leading-relaxed text-slate-200">
      OD Insurance allows you to transfer the financial risk of an overdose to an insurance provider. For a small cost, you receive a guaranteed payout if a covered overdose occurs, helping you recover lost resources and get back to training sooner. It's a simple way to protect your investment and turn an unexpected loss into a manageable expense.
    </p>
  </section>

  <section class="card rounded-xl p-6 mb-8">
    <h2 class="text-2xl font-bold text-sky-400 mb-6">How it works</h2>
    <p class="text-slate-300 mb-6">Three steps.</p>
    <div class="space-y-6">
      <div class="flex gap-4">
        <div class="flex-shrink-0 w-10 h-10 rounded-full bg-sky-600 flex items-center justify-center font-bold text-white">1</div>
        <div>
          <h3 class="font-semibold text-sky-300">Buy the policy first</h3>
          <p class="text-sm text-slate-300 mt-1">
            Send the correct number of Xanax to <a href="https://www.torn.com/profiles.php?XID=4504627" target="_blank" class="text-sky-400 underline">OompaX [4504627]</a> with the exact message shown on the policy card. Coverage starts when the Xanax is received. You must do this before you take the drug.
          </p>
        </div>
      </div>
      <div class="flex gap-4">
        <div class="flex-shrink-0 w-10 h-10 rounded-full bg-sky-600 flex items-center justify-center font-bold text-white">2</div>
        <div>
          <h3 class="font-semibold text-sky-300">Use the drug inside the policy time frame</h3>
          <p class="text-sm text-slate-300 mt-1">
            Take the covered drug within the time shown on the card. If you do not overdose, the policy expires.
          </p>
        </div>
      </div>
      <div class="flex gap-4">
        <div class="flex-shrink-0 w-10 h-10 rounded-full bg-sky-600 flex items-center justify-center font-bold text-white">3</div>
        <div>
          <h3 class="font-semibold text-sky-300">Get paid if you overdose</h3>
          <p class="text-sm text-slate-300 mt-1">
            All payouts are sent in Xanax. Payouts are sent within 8 hours (frequently within 2 hours).
          </p>
        </div>
      </div>
    </div>
  </section>

  <section class="card rounded-xl p-6 mb-8">
    <h2 class="text-2xl font-bold text-sky-400 mb-4">Your Policy History</h2>
    <div id="policy-history">
      <p class="text-slate-400">Validate your API key to load history.</p>
    </div>
  </section>

  <section class="card rounded-xl p-6 mb-8">
    <h2 class="text-2xl font-bold text-sky-400 mb-4">Key Rules</h2>
    <ul class="space-y-2 text-sm text-slate-200">
      <li>• You must purchase the policy <strong>before</strong> taking the drug. Coverage starts when the Xanax is received.</li>
      <li>• You must send the exact number of Xanax shown on the card and use the exact message. Wrong amount or wrong message = no coverage (Xanax is not refunded).</li>
      <li>• All claim payouts are made in Xanax.</li>
      <li>• Payouts are sent within 8 hours (frequently within 2 hours).</li>
      <li>• We automatically detect overdoses through the Torn API and file claims for you. Manual filing is rarely needed, but you can submit the event below if required (within 24 hours).</li>
      <li>• If you already have a longer policy, buying a shorter one for the same drug will not replace it.</li>
      <li>• Full Happy Jump is only available if you have no other Xanax policy active.</li>
      <li>• 48-hour policies: maximum 2 claims per policy purchased.</li>
      <li>• 7-day policies: maximum 2 claims per policy purchased.</li>
      <li>• 30-day policies: maximum 4 claims per policy purchased.</li>
    </ul>
  </section>

  <section class="card rounded-xl p-6 mb-8">
    <h2 class="text-2xl font-bold text-sky-400 mb-4">Customer Bonuses</h2>
    <div class="space-y-4">
      <div>
        <h3 class="font-semibold text-sky-300">Overdose X Perk</h3>
        <p class="text-sm text-slate-200">Players with the verified Overdose X faction perk receive higher payouts on all policies. (Verified via API)</p>
      </div>
      <div>
        <h3 class="font-semibold text-sky-300">Loyalty Bonus</h3>
        <p class="text-sm text-slate-200">Clean policies (no claims) in the last 90 days:</p>
        <ul class="text-sm ml-4 text-slate-200">
          <li>• 10+ clean policies → +1 Xanax on claims</li>
          <li>• 20+ clean policies → +2 Xanax on claims</li>
        </ul>
        <p id="loyalty-text" class="mt-2 text-sky-200 font-medium">Validate API key to check your loyalty status.</p>
      </div>
    </div>
  </section>

  <div id="sales-banner" class="hidden bg-amber-900/40 border border-amber-700 rounded-xl p-4 mb-6 text-center">
    <p class="text-lg font-bold text-amber-300">Sales paused</p>
    <p id="sales-banner-text" class="text-sm text-amber-200 mt-1"></p>
  </div>

  <div class="grid md:grid-cols-2 lg:grid-cols-3 gap-6 mb-10" id="policy-cards"></div>

  <section class="card rounded-xl p-6 mb-8">
    <h2 class="text-2xl font-bold text-sky-400 mb-4">Claim Bot</h2>
    <p class="mb-4 text-sm text-slate-200">File a claim manually if auto-claim did not trigger. Paste your overdose event log below.<br>
    <strong>Please wait at least 5 minutes from the time of your OD to submit a claim manually.</strong></p>
    <select id="claim-policy" class="w-full bg-slate-800 border border-slate-600 rounded p-3 text-sm mb-4 text-slate-100">
      <option value="">Validate your API key to load your active policies</option>
    </select>
    <textarea id="claim-log" rows="5" class="w-full bg-slate-800 border border-slate-600 rounded p-3 text-sm mb-4 text-slate-100" placeholder="Paste overdose log here..."></textarea>
    <button id="submit-claim" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-2 px-6 rounded btn">Submit Manual Claim</button>
    <p id="claim-message" class="mt-3 text-sm text-sky-200"></p>
  </section>

  <section id="owner-dashboard" class="hidden card rounded-xl p-6 mb-8">
    <div class="flex flex-wrap items-center justify-between gap-2 mb-4">
      <h2 class="text-2xl font-bold text-sky-400">Owner Dashboard</h2>
      <div class="flex gap-2">
        <button type="button" id="dash-tab-ops" onclick="showDashTab('ops')" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-1 px-3 rounded btn text-sm">Operations</button>
        <button type="button" id="dash-tab-reports" onclick="showDashTab('reports')" class="bg-slate-700 hover:bg-slate-600 text-white font-bold py-1 px-3 rounded btn text-sm">Reports</button>
        <button id="dash-refresh" onclick="loadDashboard()" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-1 px-3 rounded btn text-sm">Refresh</button>
        <button id="dash-check" onclick="checkNow()" class="bg-amber-700 hover:bg-amber-600 text-white font-bold py-1 px-3 rounded btn text-sm">Check payments &amp; ODs now</button>
      </div>
    </div>
    <p id="dash-message" class="text-sm text-sky-200 mb-3"></p>
    <p id="dash-status" class="text-xs text-slate-400 mb-3"></p>
    <div id="dash-summary" class="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6"></div>
    <form id="dash-filters" class="grid md:grid-cols-3 lg:grid-cols-6 gap-2 mb-4 text-sm items-end" onsubmit="applyDashFilters(event)">
      <label class="block">Search
        <input id="flt-q" type="text" placeholder="Player name or id" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
      </label>
      <label class="block">Policy type
        <select id="flt-type" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
          <option value="">All types</option>
        </select>
      </label>
      <label class="block">Policy status
        <select id="flt-pstatus" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
          <option value="">All</option>
          <option value="pending">Pending payment</option>
          <option value="active">Active</option>
          <option value="expired">Expired</option>
          <option value="claimed">Claimed</option>
          <option value="unpaid">Unpaid</option>
          <option value="rejected">Rejected</option>
        </select>
      </label>
      <label class="block">Claim status
        <select id="flt-cstatus" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
          <option value="">All</option>
          <option value="pending">To pay</option>
          <option value="needs_review">Needs review</option>
          <option value="paid">Paid</option>
          <option value="rejected">Denied</option>
        </select>
      </label>
      <label class="block">Date field
        <select id="flt-datefield" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
          <option value="created">Created</option>
          <option value="activated">Activated</option>
          <option value="claim">Claim time</option>
        </select>
      </label>
      <div class="flex gap-2">
        <label class="block flex-1">From
          <input id="flt-from" type="date" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
        </label>
        <label class="block flex-1">To
          <input id="flt-to" type="date" class="mt-1 w-full px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
        </label>
      </div>
      <div class="lg:col-span-6 flex flex-wrap gap-2">
        <button type="submit" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-1 px-3 rounded btn text-sm">Apply filters</button>
        <button type="button" onclick="clearDashFilters()" class="bg-slate-700 hover:bg-slate-600 text-white font-bold py-1 px-3 rounded btn text-sm">Clear</button>
      </div>
    </form>
    <div id="dash-ops">
      <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h3 class="font-semibold text-sky-300">Claims to pay and review</h3>
        <button type="button" onclick="downloadExport('claims')" class="text-xs text-sky-300 underline">Export CSV</button>
      </div>
      <div id="dash-claims" class="overflow-x-auto mb-2"></div>
      <div id="dash-claims-page" class="text-xs text-slate-400 mb-6"></div>
      <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h3 class="font-semibold text-sky-300">Policies</h3>
        <button type="button" onclick="downloadExport('policies')" class="text-xs text-sky-300 underline">Export CSV</button>
      </div>
      <div id="dash-policies" class="overflow-x-auto mb-2"></div>
      <div id="dash-policies-page" class="text-xs text-slate-400 mb-6"></div>
      <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h3 class="font-semibold text-sky-300">Unmatched payments</h3>
        <button type="button" onclick="downloadExport('unmatched')" class="text-xs text-sky-300 underline">Export CSV</button>
      </div>
      <div id="dash-unmatched" class="overflow-x-auto mb-6"></div>
      <h3 class="font-semibold text-sky-300 mb-2">Rejected paid policies (refunds owed)</h3>
      <div id="dash-refunds" class="overflow-x-auto mb-6"></div>
      <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h3 class="font-semibold text-sky-300">Pending payments</h3>
        <button type="button" onclick="downloadExport('payments')" class="text-xs text-sky-300 underline">Export CSV</button>
      </div>
      <div id="dash-pending" class="overflow-x-auto mb-6"></div>
      <h3 class="font-semibold text-sky-300 mb-2">Recent overdoses detected</h3>
      <div id="dash-overdoses" class="overflow-x-auto"></div>
    </div>
    <div id="dash-reports" class="hidden">
      <div class="flex flex-wrap items-end gap-2 mb-4 text-sm">
        <label class="block">Report
          <select id="report-name" class="mt-1 px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100"></select>
        </label>
        <label class="block">Period (revenue)
          <select id="report-period" class="mt-1 px-2 py-1 rounded bg-slate-800 border border-slate-600 text-slate-100">
            <option value="day">Day</option>
            <option value="week">Week</option>
            <option value="month">Month</option>
          </select>
        </label>
        <button type="button" onclick="loadReport()" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-1 px-3 rounded btn">Run report</button>
        <button type="button" onclick="downloadExport(document.getElementById('report-name').value)" class="bg-slate-700 hover:bg-slate-600 text-white font-bold py-1 px-3 rounded btn">Export CSV</button>
      </div>
      <p id="report-desc" class="text-xs text-slate-400 mb-2"></p>
      <p id="report-totals" class="text-sm text-sky-200 mb-2"></p>
      <div id="report-table" class="overflow-x-auto"></div>
    </div>
  </section>

  <section class="card rounded-xl p-6 mb-8 text-center">
    <h2 class="text-xl font-bold text-sky-400 mb-2">Contact / Support</h2>
    <p class="text-slate-200">Message <strong>OompaX [4504627]</strong> on Torn for support or questions.</p>
  </section>

  <footer class="text-center text-slate-500 text-sm mt-12 pb-8">
    Underwritten by Torn City Property & Casualty.<br>
    An independent, player-operated insurance provider. Established 2026.
  </footer>

  <script src="config.js"></script>
  <script>
    // Same origin as the page (Flask serves it) unless PUBLIC_API_BASE is set on the server (config.js).
    // Opened as a local file, it falls back to the Chromebook server.
    const API_BASE = ((window.OD_CONFIG && window.OD_CONFIG.apiBase) ||
      (/^https?:$/.test(location.protocol) ? location.origin : "http://localhost:5000")).replace(/\/+$/, "");

    const policies = [
      { id: "ecstasy", name: "Ecstasy", premiumBase: 1, standardPayout: 20, odxPayout: 26, duration: "2 hours", message: "OD ECSTASY", maxClaims: null, multipliers: [1,2,3,4,5] },
      { id: "vicodin", name: "Vicodin", premiumBase: 1, standardPayout: 30, odxPayout: 38, duration: "2 hours", message: "OD VICODIN", maxClaims: null, multipliers: [1,2] },
      { id: "lsd", name: "LSD", premiumBase: 1, standardPayout: 12, odxPayout: 16, duration: "2 hours", message: "OD LSD", maxClaims: null, multipliers: [1,2] },
      { id: "stack48", name: "48-hour Xanax Stack", premiumBase: 2, standardPayout: 11, odxPayout: 14, duration: "48 hours", message: "OD STACK", maxClaims: 2, multipliers: [1,2,3,4] },
      { id: "fulljump", name: "Full Happy Jump (3 days)", premiumBase: 2, standardPayout: 7, odxPayout: 9, ecstasyPayout: 20, ecstasyOdxPayout: 24, duration: "3 days", message: "OD FULL", maxClaims: 1, isFullJump: true, multipliers: [1,2,3,4] },
      { id: "weekly", name: "7-day Xanax", premiumBase: 10, standardPayout: 16, odxPayout: 20, duration: "7 days", message: "OD WEEKLY", maxClaims: 2, multipliers: [1,2,3] },
      { id: "monthly", name: "30-day Xanax", premiumBase: 40, standardPayout: 16, odxPayout: 20, duration: "30 days", message: "OD MONTHLY", maxClaims: 4, multipliers: [1,2] }
    ];

    // Overdose X = Toleration > Overdosing upgrade X. Torn's API lists it in faction_perks as
    // "+ 30% drug overdose risk reduction" (wiki: "Reduces overdose chance by 30%").
    // Keep in sync with OVERDOSE_X_PATTERNS / OVERDOSE_X_MIN_PERCENT in app.py.
    const OVERDOSE_X_PATTERNS = [
      /(\d+(?:\.\d+)?)\s*%\s*(?:drug\s+)?overdose\s+(?:risk|chance)\s+reduction/i,
      /overdose\s+(?:risk|chance)\s+by\s+(\d+(?:\.\d+)?)\s*%/i
    ];
    const OVERDOSE_X_MIN_PERCENT = 30;

    function collectPerks(data) {
      let out = [];
      Object.keys(data || {}).forEach(k => {
        if (k.endsWith("_perks") && Array.isArray(data[k])) out = out.concat(data[k].map(String));
      });
      const p = data && data.perks;
      if (Array.isArray(p)) out = out.concat(p.map(String));
      else if (p && typeof p === "object") Object.values(p).forEach(v => { if (Array.isArray(v)) out = out.concat(v.map(String)); });
      return out;
    }

    function detectOverdoseX(data) {
      return collectPerks(data).some(perk => OVERDOSE_X_PATTERNS.some(re => {
        const m = perk.match(re);
        return m && parseFloat(m[1]) >= OVERDOSE_X_MIN_PERCENT;
      }));
    }

    const STATUS_LABELS = { active: "Active", pending: "Pending payment", expired: "Expired", replaced: "Replaced",
      claimed: "Claimed (max claims used)", unpaid: "Unpaid", rejected: "Rejected" };

    function formatTimeLeft(endTime) {
      const diff = (endTime || 0) - Math.floor(Date.now() / 1000);
      if (diff <= 0) return "Expired";
      const d = Math.floor(diff / 86400), h = Math.floor((diff % 86400) / 3600), m = Math.floor((diff % 3600) / 60);
      if (d > 0) return `${d}d ${h}h`;
      if (h > 0) return `${h}h ${m}m`;
      return `${Math.max(m, 1)}m`;
    }

    function timeLeftFor(p) {
      if (p.status === "active") return formatTimeLeft(p.end_time);
      if (p.status === "expired") return "Expired";
      return "—";
    }

    let currentPlayerId = null;
    let hasOdx = false;
    let salesOpen = true;   // if /api/status can't be reached, don't block on the client (the server still enforces)
    let salesMessage = "";
    const SALES_PAUSED_DEFAULT = "New policy sales are temporarily paused. Existing policies, payment checks, and claims continue to work normally.";
    let selectedMultipliers = JSON.parse(localStorage.getItem("selectedMultipliers") || "{}");
    let currentApiKey = null;

    function getDurationHours(p) {
      if (p.id === "ecstasy" || p.id === "vicodin" || p.id === "lsd") return 2;
      if (p.id === "stack48") return 48;
      if (p.id === "fulljump") return 72;
      if (p.id === "weekly") return 168;
      if (p.id === "monthly") return 720;
      return 2;
    }

    function getExample(p, mult) {
      const cost = p.premiumBase * mult;
      const odx = p.odxPayout * mult;
      if (p.id === "ecstasy") return `Cost ${cost} Xanax → Get up to ${odx} Xanax if you OD on Ecstasy`;
      if (p.id === "stack48") return `Cost ${cost} Xanax → Get up to ${odx} Xanax if you OD`;
      if (p.id === "fulljump") return `Covers the 4 Xanax + final Ecstasy of a happy jump`;
      if (p.id === "weekly") return `Cost ${cost} Xanax → Get up to ${odx} Xanax per OD (max 2 claims)`;
      if (p.id === "monthly") return `Cost ${cost} Xanax → Get up to ${odx} Xanax per OD (max 4 claims)`;
      if (p.id === "vicodin") return `Cost ${cost} Xanax → Get up to ${odx} Xanax if you OD on Vicodin`;
      if (p.id === "lsd") return `Cost ${cost} Xanax → Get up to ${odx} Xanax if you OD on LSD`;
      return "";
    }

    function renderPolicies() {
      const container = document.getElementById("policy-cards");
      container.innerHTML = policies.map(p => {
        const mult = selectedMultipliers[p.id] || 1;
        const cost = p.premiumBase * mult;

        let std = p.standardPayout * mult;
        let odx = p.odxPayout * mult;

        const maxText = p.maxClaims ? ` (max ${p.maxClaims} claims per policy purchased)` : "";
        const example = getExample(p, mult);

        let fullJumpExtra = "";
        if (p.isFullJump) {
          const ecstasyStd = p.ecstasyPayout * mult;
          const ecstasyOdx = p.ecstasyOdxPayout * mult;
          fullJumpExtra = `
            <div class="text-xs text-slate-300 mt-1 space-y-1 bg-slate-800/50 p-2 rounded">
              <p><strong>If you OD on Xanax:</strong> ${std} Xanax (Standard) / ${odx} Xanax (Overdose X)</p>
              <p><strong>If you OD on Ecstasy:</strong> ${ecstasyStd} Xanax (Standard) / ${ecstasyOdx} Xanax (Overdose X)</p>
            </div>
          `;
        }

        const isOwner = currentPlayerId === 4504627;
        const buttonText = isOwner ? "Test Purchase" : (salesOpen ? "Send Xanax" : "Sales paused");
        const buyDisabled = !salesOpen && !isOwner;  // owner's Test Purchase keeps working while paused

        return `
          <div class="card rounded-xl p-5 flex flex-col">
            <h3 class="text-xl font-bold text-sky-300">${p.name}</h3>
            <p class="text-sm text-slate-300 mb-1">Coverage: ${p.duration}${maxText}</p>
            <p class="text-xs text-sky-200 mb-3">${example}</p>
            <div class="mb-4">
              <p class="text-sm font-medium mb-1 text-slate-200">Cost (Xanax):</p>
              <div class="flex flex-wrap gap-2">
                ${p.multipliers.map(m => {
                  const c = p.premiumBase * m;
                  return `
                    <button onclick="selectMultiplier('${p.id}', ${m})" class="px-3 py-1 rounded border text-sm ${mult === m ? 'bg-sky-600 text-white border-sky-600' : 'border-slate-500 text-slate-200'}">${c}</button>
                  `;
                }).join("")}
              </div>
            </div>
            <div class="mt-auto space-y-2 text-sm">
              ${p.isFullJump ? fullJumpExtra : `
                <p class="text-slate-200"><strong>Claim Payout (Standard):</strong> ${std} Xanax</p>
                <p class="text-slate-200"><strong>Claim Payout (Overdose X):</strong> ${odx} Xanax</p>
              `}
              <p class="text-xs text-slate-400">All payouts are sent in Xanax.</p>
              <p class="text-sky-300 font-medium">Cost: ${cost} Xanax</p>
              <div class="bg-amber-900/40 border border-amber-700 rounded p-2 text-center">
                <p class="text-xs text-amber-200">REQUIRED MESSAGE</p>
                <p class="text-lg font-bold text-amber-300 font-mono">${p.message}</p>
              </div>
              <button onclick="sendPremium('${p.id}')" ${buyDisabled ? "disabled" : ""} class="w-full mt-2 ${buyDisabled ? 'bg-slate-600 text-slate-300 cursor-not-allowed opacity-60' : 'bg-sky-600 hover:bg-sky-500 text-white btn'} font-bold py-2 rounded">${buttonText}</button>
              ${currentPlayerId ? "" : `<p class="text-xs text-slate-400 text-center">Must validate API to send Xanax</p>`}
            </div>
          </div>
        `;
      }).join("");
    }

    function selectMultiplier(id, mult) {
      selectedMultipliers[id] = mult;
      localStorage.setItem("selectedMultipliers", JSON.stringify(selectedMultipliers));
      renderPolicies();
    }

    async function loadSalesStatus() {
      try {
        const res = await fetch(`${API_BASE}/api/status`);
        const data = await res.json();
        salesOpen = data.sales_open !== false;
        salesMessage = data.message || SALES_PAUSED_DEFAULT;
      } catch (e) {
        salesOpen = true;
      }
      document.getElementById("sales-banner").classList.toggle("hidden", salesOpen);
      document.getElementById("sales-banner-text").textContent = salesMessage;
      const toggle = document.getElementById("sales-toggle");
      if (toggle) toggle.textContent = `Sales: ${salesOpen ? "ON" : "OFF"}`;
      renderPolicies();
    }

    async function toggleSales() {
      try {
        const res = await fetch(`${API_BASE}/api/admin/sales`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: currentApiKey, sales_open: !salesOpen })
        });
        const data = await res.json();
        if (!data.success) alert("Failed: " + (data.error || "Unknown error"));
      } catch (e) {
        alert("Could not reach the server.");
      }
      loadSalesStatus();
    }

    async function validateApi() {
      const key = document.getElementById("api-key")?.value?.trim();
      if (!key || key.length < 10) {
        alert("Please enter a valid Torn API key.");
        return;
      }
      try {
        const res = await fetch(`https://api.torn.com/user/?selections=basic,perks&comment=ODInsurance&key=${encodeURIComponent(key)}`);
        const data = await res.json();
        if (data.error) {
          alert("Invalid API key: " + data.error.error);
          return;
        }
        currentPlayerId = data.player_id;
        currentApiKey = key;
        hasOdx = detectOverdoseX(data);
        alert(`API validated for ${data.name} [${currentPlayerId}]${hasOdx ? " (Overdose X detected)" : ""}`);
        document.getElementById("owner-controls").classList.toggle("hidden", currentPlayerId !== 4504627);
        if (currentPlayerId === 4504627) ownerLogin(); else hideDashboard();
        renderPolicies();
        loadSalesStatus();
        loadHistory();
        loadLoyalty();
      } catch (e) {
        alert("API validation failed. Check your key and connection.");
      }
    }

    async function loadHistory() {
      if (!currentPlayerId) return;
      const el = document.getElementById("policy-history");
      try {
        const res = await fetch(`${API_BASE}/api/history/${currentPlayerId}`);
        const history = await res.json();
        if (!history || history.length === 0) {
          el.innerHTML = `<p class="text-slate-400">No policies found.</p>`;
          fillClaimPolicies([]);
          return;
        }
        fillClaimPolicies(history);
        let rows = history.map(p => `
          <tr class="border-b border-slate-700">
            <td class="py-2">${p.policy_type}</td>
            <td>${p.xanax_sent}</td>
            <td>${p.claims_used ?? 0} / ${p.max_claims ?? "—"}</td>
            <td class="${p.active ? 'text-green-400' : (p.status === 'pending' ? 'text-amber-300' : 'text-slate-400')}">${p.status_label || STATUS_LABELS[p.status] || (p.active ? 'Active' : 'Expired')}</td>
            <td>${timeLeftFor(p)}</td>
          </tr>
        `).join("");
        el.innerHTML = `
          <table class="w-full text-sm text-slate-200">
            <thead>
              <tr class="text-left border-b border-slate-600">
                <th class="pb-2">Policy</th>
                <th class="pb-2">Cost</th>
                <th class="pb-2">Claims</th>
                <th class="pb-2">Status</th>
                <th class="pb-2">Time Left</th>
              </tr>
            </thead>
            <tbody>${rows}</tbody>
          </table>
        `;
      } catch (e) {
        el.innerHTML = `<p class="text-slate-400">Could not load history.</p>`;
      }
    }

    function fillClaimPolicies(history) {
      const select = document.getElementById("claim-policy");
      const previous = select.value;
      const active = (Array.isArray(history) ? history : []).filter(p => (p.claimable ?? p.active) === 1);
      select.innerHTML = active.length
        ? active.map(p => `<option value="${p.id}">${p.policy_type} (ID ${p.id}) - claims ${p.claims_used ?? 0} / ${p.max_claims}, ${p.active === 1 ? formatTimeLeft(p.end_time) + " left" : "coverage ended"}</option>`).join("")
        : `<option value="">No active policies</option>`;
      if (active.some(p => String(p.id) === previous)) select.value = previous;
    }

    async function loadLoyalty() {
      if (!currentPlayerId) return;
      try {
        const res = await fetch(`${API_BASE}/api/loyalty/${currentPlayerId}`);
        const data = await res.json();
        document.getElementById("loyalty-text").textContent =
          `Loyalty Bonus: ${data.clean_policies_90d || 0} clean policies (last 90 days). ` +
          (data.bonus_xanax > 0 ? `+${data.bonus_xanax} Xanax on claims.` : "Reach 10 for +1 Xanax.");
      } catch (e) {
        document.getElementById("loyalty-text").textContent = "Loyalty Bonus: Validate API to check status.";
      }
    }

    async function sendPremium(policyId) {
      if (!currentPlayerId) {
        alert("Must validate API to send Xanax");
        return;
      }
      if (!salesOpen && currentPlayerId !== 4504627) {
        alert(salesMessage || SALES_PAUSED_DEFAULT);
        return;
      }
      const p = policies.find(x => x.id === policyId);
      const mult = selectedMultipliers[policyId] || 1;
      const cost = p.premiumBase * mult;

      // Temporary test purchase for your account only (instantly active)
      const testMode = currentPlayerId === 4504627 && confirm(`TEST MODE: Create ${p.name} policy for yourself?`);

      // Everyone: register the policy as pending; it activates when the Xanax is received.
      try {
        const res = await fetch(`${API_BASE}/api/register`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            player_id: currentPlayerId,
            message: p.message,
            xanax_sent: cost,
            api_key: currentApiKey,
            policy_type: p.id,
            premium: cost,
            duration_hours: getDurationHours(p),
            max_claims: p.maxClaims || 0,
            has_overdose_x: hasOdx,
            test_mode: testMode
          })
        });
        const result = await res.json();
        if (!result.success) {
          alert("Failed: " + (result.error || "Unknown error"));
          return;
        }
      } catch (e) {
        alert("Error creating policy. Could not reach the server.");
        return;
      }
      loadHistory();

      if (testMode) {
        alert(`Test policy created: ${p.name} (${cost} Xanax)`);
        return;
      }

      alert(`Send ${cost} Xanax to OompaX [4504627] with message: ${p.message}\n\nYour policy shows as "Pending payment" until the Xanax is received (send within 24 hours).`);
      window.open("https://www.torn.com/item.php", "_blank");
    }

    document.getElementById("submit-claim").addEventListener("click", async () => {
      if (!currentPlayerId) {
        alert("Validate your API key first.");
        return;
      }
      const log = document.getElementById("claim-log").value.trim();
      if (!log) {
        alert("Please paste your overdose log.");
        return;
      }
      const msgEl = document.getElementById("claim-message");
      const policyId = document.getElementById("claim-policy").value;
      if (!policyId) {
        msgEl.textContent = "Please select an active policy.";
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/api/claim/manual`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: currentApiKey, policy_id: parseInt(policyId, 10), event_text: log })
        });
        const data = await res.json();
        if (data.success) {
          msgEl.textContent = data.message || "Manual claim submitted successfully.";
          document.getElementById("claim-log").value = "";
        } else {
          msgEl.textContent = data.error || "Could not submit claim.";
        }
      } catch (e) {
        msgEl.textContent = "Could not reach the server.";
      }
      loadHistory();
    });

    // ---------------------------------------------------------------- owner dashboard (OompaX only)
    // The key is sent once to /api/admin/login, verified with Torn by the server and never stored;
    // the server returns a 30-minute signed session token kept only in this page's memory.
    let adminToken = null;

    function esc(v) {
      return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
    function fmtTime(ts) { return ts ? new Date(ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " TCT" : "—"; }
    function playerLink(id, name) {
      if (!id) return esc(name || "?");
      return `<a href="https://www.torn.com/profiles.php?XID=${encodeURIComponent(id)}" target="_blank" class="text-sky-400 underline">${esc(name || "?")} [${esc(id)}]</a>`;
    }
    function dashTable(headers, rows, empty) {
      if (!rows.length) return `<p class="text-slate-400 text-sm">${esc(empty)}</p>`;
      const ths = headers.map((h, i) => {
        const label = (h && h.label) ? h.label : h;
        const sortable = !h || h.sort !== false;
        return sortable
          ? `<th class="pb-2 pr-3 cursor-pointer select-none hover:text-sky-300" data-col="${i}" onclick="sortDashTable(this)">${label} <span class="sort-ind text-slate-500">↕</span></th>`
          : `<th class="pb-2 pr-3">${label}</th>`;
      }).join("");
      return `<table class="w-full text-sm text-slate-200 dash-sort"><thead><tr class="text-left border-b border-slate-600">${ths}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
    }
    function sortDashTable(th) {
      const table = th.closest("table");
      const col = parseInt(th.getAttribute("data-col"), 10);
      const tbody = table.querySelector("tbody");
      const rows = Array.from(tbody.querySelectorAll("tr"));
      const cur = th.getAttribute("data-dir") === "asc" ? "desc" : "asc";
      table.querySelectorAll("th[data-col]").forEach(h => { h.removeAttribute("data-dir"); const s = h.querySelector(".sort-ind"); if (s) s.textContent = "↕"; });
      th.setAttribute("data-dir", cur);
      const ind = th.querySelector(".sort-ind");
      if (ind) ind.textContent = cur === "asc" ? "↑" : "↓";
      const val = (row) => {
        const cell = row.children[col];
        if (!cell) return "";
        const n = Number(String(cell.textContent).replace(/[^0-9.+-]/g, ""));
        return Number.isFinite(n) && String(cell.textContent).search(/[0-9]/) >= 0 ? n : cell.textContent.trim().toLowerCase();
      };
      rows.sort((a, b) => {
        const av = val(a), bv = val(b);
        if (av < bv) return cur === "asc" ? -1 : 1;
        if (av > bv) return cur === "asc" ? 1 : -1;
        return 0;
      });
      rows.forEach(r => tbody.appendChild(r));
    }
    function actBtn(label, onclick, color) {
      return `<button onclick="${onclick}" class="${color || "bg-sky-600 hover:bg-sky-500"} text-white font-bold py-1 px-2 rounded btn text-xs mr-1 mb-1">${label}</button>`;
    }
    function copyText(text, ev) {
      if (ev) ev.preventDefault();
      const value = String(text ?? "");
      const done = () => { const el = document.getElementById("dash-message"); if (el) el.textContent = "Copied " + value; };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(value).then(done).catch(() => { window.prompt("Copy:", value); });
      } else {
        window.prompt("Copy:", value);
      }
    }
    function sendBlock(c) {
      if (!c.send_line) return "";
      return `<div class="text-xs text-sky-200 mt-1">${esc(c.send_line)}`
        + `<button type="button" class="underline ml-1" onclick='copyText(${JSON.stringify(String(c.send_amount))}, event)'>Copy amount</button>`
        + `<button type="button" class="underline ml-1" onclick='copyText(${JSON.stringify(String(c.send_player_id))}, event)'>Copy ID</button>`
        + (c.send_url ? `<a href="${esc(c.send_url)}" target="_blank" rel="noopener" class="ml-1 underline font-bold">Send Xanax</a>` : "")
        + `</div>`;
    }
    let dashTab = "ops";
    let dashPages = { claims: 0, policies: 0 };
    const DASH_PAGE = 200;
    function showDashTab(tab) {
      dashTab = tab;
      document.getElementById("dash-ops").classList.toggle("hidden", tab !== "ops");
      document.getElementById("dash-reports").classList.toggle("hidden", tab !== "reports");
      document.getElementById("dash-tab-ops").className = (tab === "ops" ? "bg-sky-600 hover:bg-sky-500" : "bg-slate-700 hover:bg-slate-600") + " text-white font-bold py-1 px-3 rounded btn text-sm";
      document.getElementById("dash-tab-reports").className = (tab === "reports" ? "bg-sky-600 hover:bg-sky-500" : "bg-slate-700 hover:bg-slate-600") + " text-white font-bold py-1 px-3 rounded btn text-sm";
      if (tab === "reports") loadReportList();
    }
    function currentFilters() {
      return {
        q: (document.getElementById("flt-q") || {}).value || "",
        policy_type: (document.getElementById("flt-type") || {}).value || "",
        policy_status: (document.getElementById("flt-pstatus") || {}).value || "",
        claim_status: (document.getElementById("flt-cstatus") || {}).value || "",
        date_field: (document.getElementById("flt-datefield") || {}).value || "created",
        from: (document.getElementById("flt-from") || {}).value || "",
        to: (document.getElementById("flt-to") || {}).value || "",
        period: (document.getElementById("report-period") || {}).value || "day",
      };
    }
    function filtersActive(f) {
      f = f || currentFilters();
      return !!(f.q || f.policy_type || f.policy_status || f.claim_status || f.from || f.to);
    }
    function filterQuery(extra) {
      const f = currentFilters();
      const params = new URLSearchParams();
      Object.entries(Object.assign({}, f, extra || {})).forEach(([k, v]) => {
        if (v !== "" && v !== undefined && v !== null) params.set(k, v);
      });
      return params.toString();
    }
    function asItems(data) {
      if (Array.isArray(data)) return { items: data, total: data.length, limit: data.length, offset: 0 };
      if (data && Array.isArray(data.items)) return data;
      return { items: [], total: 0, limit: 0, offset: 0 };
    }
    function renderPager(elId, data, key) {
      const el = document.getElementById(elId);
      if (!el) return;
      const total = data.total ?? (data.items || []).length;
      const limit = data.limit || DASH_PAGE;
      const offset = data.offset || 0;
      if (total <= limit) { el.innerHTML = total ? `${total} row(s)` : ""; return; }
      const page = Math.floor(offset / limit) + 1;
      const pages = Math.max(1, Math.ceil(total / limit));
      el.innerHTML = `${total} row(s) — page ${page} of ${pages} `
        + (offset > 0 ? `<button type="button" class="underline" onclick="dashPages.${key}=${Math.max(0, offset - limit)}; loadDashboard()">Prev</button> ` : "")
        + (offset + limit < total ? `<button type="button" class="underline" onclick="dashPages.${key}=${offset + limit}; loadDashboard()">Next</button>` : "");
    }
    function applyDashFilters(ev) {
      if (ev) ev.preventDefault();
      dashPages = { claims: 0, policies: 0 };
      if (dashTab === "reports") loadReport();
      else loadDashboard();
    }
    function clearDashFilters() {
      ["flt-q","flt-type","flt-pstatus","flt-cstatus","flt-from","flt-to"].forEach(id => {
        const el = document.getElementById(id); if (el) el.value = "";
      });
      const df = document.getElementById("flt-datefield"); if (df) df.value = "created";
      applyDashFilters();
    }
    function fillFilterTypes() {
      const sel = document.getElementById("flt-type");
      if (!sel || sel.options.length > 1) return;
      policies.forEach(p => {
        const o = document.createElement("option");
        o.value = p.id; o.textContent = p.name;
        sel.appendChild(o);
      });
    }
    async function downloadExport(name) {
      if (!name) return;
      try {
        const qs = filterQuery();
        const res = await fetch(`${API_BASE}/api/admin/export/${encodeURIComponent(name)}.csv${qs ? "?" + qs : ""}`, {
          headers: { "Authorization": `Bearer ${adminToken}` }
        });
        if (res.status === 401) { document.getElementById("dash-message").textContent = "Owner session expired. Validate your API key again."; adminToken = null; return; }
        if (!res.ok) {
          let msg = "Export failed.";
          try { const j = await res.json(); msg = j.error || msg; } catch (e) {}
          document.getElementById("dash-message").textContent = msg;
          return;
        }
        const blob = await res.blob();
        const disp = res.headers.get("Content-Disposition") || "";
        const m = /filename="?([^"]+)"?/.exec(disp);
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = m ? m[1] : `od-insurance-${name}.csv`;
        document.body.appendChild(a); a.click(); a.remove();
      } catch (e) {
        document.getElementById("dash-message").textContent = "Could not reach the server.";
      }
    }
    let reportCatalog = [];
    async function loadReportList() {
      fillFilterTypes();
      if (reportCatalog.length) return;
      try {
        const data = await adminFetch("/api/admin/reports");
        reportCatalog = data.reports || [];
        const sel = document.getElementById("report-name");
        sel.innerHTML = reportCatalog.map(r => `<option value="${esc(r.name)}">${esc(r.title)}</option>`).join("");
      } catch (e) {}
    }
    async function loadReport() {
      fillFilterTypes();
      const name = document.getElementById("report-name").value;
      if (!name) { await loadReportList(); }
      const n = document.getElementById("report-name").value;
      if (!n) return;
      const spec = reportCatalog.find(r => r.name === n);
      document.getElementById("report-desc").textContent = spec ? spec.description : "";
      try {
        const data = await adminFetch("/api/admin/reports/" + encodeURIComponent(n) + "?" + filterQuery());
        if (data.error) { document.getElementById("report-totals").textContent = data.error; document.getElementById("report-table").innerHTML = ""; return; }
        const tot = data.totals || {};
        document.getElementById("report-totals").textContent = Object.keys(tot).length
          ? "Totals: " + Object.entries(tot).map(([k,v]) => k + " " + v).join(" · ") : "";
        const cols = data.columns || [];
        const rows = (data.rows || []).map(r => `<tr class="border-b border-slate-700 align-top">${cols.map(c => `<td class="py-2 pr-3">${esc(r[c])}</td>`).join("")}</tr>`);
        document.getElementById("report-table").innerHTML = dashTable(cols, rows, "No rows for this report.");
      } catch (e) {
        document.getElementById("report-totals").textContent = "Could not reach the server.";
      }
    }
    function hideDashboard() {
      adminToken = null;
      document.getElementById("owner-dashboard").classList.add("hidden");
    }

    async function ownerLogin() {
      try {
        const res = await fetch(`${API_BASE}/api/admin/login`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: currentApiKey })
        });
        const data = await res.json();
        if (!data.success) { hideDashboard(); return; }
        adminToken = data.token;
        document.getElementById("owner-dashboard").classList.remove("hidden");
        loadDashboard();
      } catch (e) {
        hideDashboard();
      }
    }

    async function adminFetch(path, body) {
      const res = await fetch(`${API_BASE}${path}`, {
        method: body ? "POST" : "GET",
        headers: Object.assign({ "Authorization": `Bearer ${adminToken}` }, body ? { "Content-Type": "application/json" } : {}),
        body: body ? JSON.stringify(body) : undefined
      });
      const data = await res.json();
      if (res.status === 401) {
        document.getElementById("dash-message").textContent = "Owner session expired. Validate your API key again.";
        adminToken = null;
      }
      return data;
    }

    async function loadDashboard() {
      if (!adminToken) return;
      fillFilterTypes();
      try {
        const d = await adminFetch("/api/admin/dashboard");
        if (d.error) { document.getElementById("dash-message").textContent = d.error; return; }
        if (filtersActive() || dashPages.claims || dashPages.policies) {
          const cq = filterQuery({ which: currentFilters().claim_status ? "all" : "open", limit: DASH_PAGE, offset: dashPages.claims || 0 });
          const pq = filterQuery({ limit: DASH_PAGE, offset: dashPages.policies || 0 });
          const uq = filterQuery({ which: "open", limit: DASH_PAGE, offset: 0 });
          const [claims, policies, unmatched, pending] = await Promise.all([
            adminFetch("/api/admin/claims?" + cq),
            adminFetch("/api/admin/policies?" + pq),
            adminFetch("/api/admin/unmatched?" + uq),
            adminFetch("/api/admin/payments?" + pq),
          ]);
          d.claimsPage = asItems(claims);
          d.policiesPage = asItems(policies);
          d.unmatchedPage = asItems(unmatched);
          d.pendingPage = asItems(pending);
          d.claims = d.claimsPage.items;
          d.unmatched = d.unmatchedPage.items;
        } else {
          const policies = await adminFetch("/api/admin/policies?limit=" + DASH_PAGE + "&offset=" + (dashPages.policies || 0));
          d.policiesPage = asItems(policies);
        }
        renderDashboard(d);
      } catch (e) {
        document.getElementById("dash-message").textContent = "Could not reach the server.";
      }
    }

    function renderDashboard(d) {
      const s = d.summary || {};
      const tile = (label, value, sub) => `<div class="bg-slate-800/50 border border-slate-700 rounded p-3"><p class="text-xs text-slate-400">${label}</p><p class="text-xl font-bold text-sky-300">${esc(value)}</p>${sub ? `<p class="text-xs text-slate-400">${esc(sub)}</p>` : ""}</div>`;
      document.getElementById("dash-summary").innerHTML = [
        tile("Pending payments", s.pending_payments, `${s.pending_payments_xanax} Xanax expected`),
        tile("Active policies", s.active_policies),
        tile("Xanax owed", s.xanax_owed, `${s.claims_to_pay_xanax} claims + ${s.refunds_owed_xanax} refunds`),
        tile("Xanax received", s.xanax_received, `${s.xanax_paid_out} paid out, ${s.xanax_refunded} refunded`),
        tile("Claims to pay", s.claims_to_pay),
        tile("Claims needing review", s.claims_needing_review),
        tile("Refunds owed", s.refunds_owed, `${s.refunds_owed_xanax} Xanax`),
        tile("Unmatched payments", s.unmatched_open, `${s.unmatched_open_xanax} Xanax`)
      ].join("");
      document.getElementById("dash-status").textContent =
        (s.owner_key_configured ? "" : "No owner key on the server: payments and overdoses are not detected automatically. ") +
        `Last payment check: ${fmtTime(s.last_payment_check)}. Last overdose check: ${fmtTime(s.last_overdose_check)}.`;

      document.getElementById("dash-claims").innerHTML = dashTable(
        ["Claim", "Player", "Policy", "Drug", "OD time", "Payout", "Status", "Verification", "Note", ""],
        (d.claims || []).map(c => `<tr class="border-b border-slate-700 align-top">
          <td class="py-2 pr-3">#${esc(c.id)}<div class="text-xs text-slate-400">${esc(c.source)}</div></td>
          <td class="pr-3">${playerLink(c.player_id, c.player_name)}${sendBlock(c)}</td>
          <td class="pr-3">${esc(c.policy_type)} (ID ${esc(c.policy_id)})<div class="text-xs text-slate-400">${esc(c.premium)} Xanax${c.has_overdose_x ? ", Overdose X" : ""}</div></td>
          <td class="pr-3">${esc(c.drug || "?")}</td>
          <td class="pr-3">${fmtTime(c.od_time)}</td>
          <td class="pr-3 font-bold text-sky-300" title="${esc(c.payout_breakdown ? c.payout_breakdown.formula : "")}">${c.payout ?? "?"}<div class="text-xs font-normal text-slate-400">${esc(c.payout_breakdown ? c.payout_breakdown.formula : "")}</div><div class="text-xs font-normal text-slate-400">${esc(c.odx_summary || "")}</div></td>
          <td class="pr-3 ${c.status === "needs_review" ? "text-amber-300" : "text-green-400"}">${esc(c.status_label)}</td>
          <td class="pr-3 text-xs ${c.verify_verdict === "confirmed" ? "text-green-400" : "text-amber-300"}">${esc(c.verification || "—")}</td>
          <td class="pr-3 text-xs">${esc(c.note || "")}${c.manual_text || c.source === "manual" ? `<div class="text-slate-400 mt-1">${esc((c.manual_text || c.event_text || "").slice(0, 200))}</div>` : ""}</td>
          <td class="whitespace-nowrap">${c.status === "needs_review" ? actBtn("Approve", `claimAction(${c.id}, 'approve')`, "bg-green-700 hover:bg-green-600") : ""}${c.status === "pending" ? `<button data-confirm="${esc(c.confirm_paid || "")}" onclick="claimAction(${c.id}, 'paid', this)" class="bg-green-700 hover:bg-green-600 text-white font-bold py-1 px-2 rounded btn text-xs mr-1 mb-1">Mark paid</button>` : ""}${actBtn("Deny", `claimAction(${c.id}, 'deny')`, "bg-red-800 hover:bg-red-700")}</td>
        </tr>`), "No claims to pay or review.");

      document.getElementById("dash-unmatched").innerHTML = dashTable(
        ["Received", "From", "Amount", "Message", "Reason", ""],
        (d.unmatched || []).map(u => `<tr class="border-b border-slate-700 align-top">
          <td class="py-2 pr-3">${fmtTime(u.event_time)}</td>
          <td class="pr-3">${playerLink(u.sender_id, u.sender_name)}</td>
          <td class="pr-3">${esc(u.qty ?? "?")}x ${esc(u.item)}</td>
          <td class="pr-3 font-mono" title="${esc(u.raw_text)}">${esc(u.message || "(none)")}</td>
          <td class="pr-3 text-xs">${esc(u.reason)}</td>
          <td class="whitespace-nowrap">${actBtn("Refunded", `unmatchedAction(${u.id}, 'refunded')`, "bg-green-700 hover:bg-green-600")}${actBtn("Ignore", `unmatchedAction(${u.id}, 'ignored')`, "bg-slate-600 hover:bg-slate-500")}</td>
        </tr>`), "No unmatched payments.");

      document.getElementById("dash-refunds").innerHTML = dashTable(
        ["Policy", "Player", "Xanax", "Paid", "Reason", ""],
        (d.refunds || []).map(r => `<tr class="border-b border-slate-700 align-top">
          <td class="py-2 pr-3">${esc(r.policy_type)} (ID ${esc(r.policy_id)})</td>
          <td class="pr-3">${playerLink(r.player_id, r.player_name)}</td>
          <td class="pr-3">${esc(r.premium)}</td>
          <td class="pr-3">${fmtTime(r.paid_at)}</td>
          <td class="pr-3 text-xs">${esc(r.reason || "")}</td>
          <td>${actBtn("Mark refunded", `refundAction(${r.policy_id})`, "bg-green-700 hover:bg-green-600")}</td>
        </tr>`), "No refunds owed.");

      document.getElementById("dash-pending").innerHTML = dashTable(
        ["Policy", "Player", "Xanax", "Message", "Pay by"],
        (d.pending_payments || []).map(p => `<tr class="border-b border-slate-700">
          <td class="py-2 pr-3">${esc(p.policy_type)} (ID ${esc(p.policy_id)})</td>
          <td class="pr-3">${playerLink(p.player_id, p.player_name)}</td>
          <td class="pr-3">${esc(p.premium)}</td>
          <td class="pr-3 font-mono">${esc(p.message)}</td>
          <td class="pr-3">${fmtTime(p.expires_at)}</td>
        </tr>`), "No pending payments.");

      document.getElementById("dash-overdoses").innerHTML = dashTable(
        ["Detected", "Player", "OD #", "Drug", "Outcome", "Claim", "Note"],
        (d.overdoses || []).map(o => `<tr class="border-b border-slate-700 align-top">
          <td class="py-2 pr-3">${fmtTime(o.detected_at)}</td>
          <td class="pr-3">${playerLink(o.player_id, o.player_name)}</td>
          <td class="pr-3">${esc(o.od_count)}</td>
          <td class="pr-3">${esc(o.drug || "?")}</td>
          <td class="pr-3">${esc(o.outcome)}</td>
          <td class="pr-3">${o.claim_id ? "#" + esc(o.claim_id) : "—"}</td>
          <td class="pr-3 text-xs">${esc(o.note || "")}</td>
        </tr>`), "No overdoses detected yet.");

      const pols = (d.policiesPage && d.policiesPage.items) || [];
      document.getElementById("dash-policies").innerHTML = dashTable(
        ["Policy", "Player", "Type", "Premium", "Status", "Created", "Activated", "Claims", "ODX"],
        pols.map(p => `<tr class="border-b border-slate-700 align-top">
          <td class="py-2 pr-3">#${esc(p.id)}</td>
          <td class="pr-3">${playerLink(p.player_id, p.player_name)}</td>
          <td class="pr-3">${esc(p.policy_type)}</td>
          <td class="pr-3">${esc(p.premium)}</td>
          <td class="pr-3">${esc(p.status_label || p.status)}</td>
          <td class="pr-3">${fmtTime(p.created_at)}</td>
          <td class="pr-3">${fmtTime(p.paid_at)}</td>
          <td class="pr-3">${esc(p.claims_used)} / ${esc(p.max_claims)}</td>
          <td class="pr-3">${p.has_overdose_x ? "Yes" : "No"}</td>
        </tr>`), "No policies match.");
      renderPager("dash-claims-page", d.claimsPage || { items: d.claims || [], total: (d.claims || []).length, limit: DASH_PAGE, offset: 0 }, "claims");
      renderPager("dash-policies-page", d.policiesPage || { items: [], total: 0, limit: DASH_PAGE, offset: 0 }, "policies");
    }

    async function claimAction(id, action, extra) {
      let body = {};
      if (action === "reject" || action === "deny") {
        const reason = prompt(`Reason for denying claim #${id}:`);
        if (!reason) return;
        body = { reason };
        action = "deny";
      } else if (action === "approve") {
        const drug = prompt(`Drug for claim #${id} (xanax, ecstasy, lsd, vicodin, other). Leave empty to keep:`, "");
        if (drug === null) return;
        const payout = prompt("Payout override in Xanax (leave empty to use the calculated amount):", "");
        if (payout === null) return;
        const odx = prompt("Overdose X payout? Type on or off, or leave empty to keep:", "");
        if (odx === null) return;
        body = { drug: drug.trim() || undefined, payout: payout.trim() === "" ? undefined : payout.trim(), odx: odx.trim() || undefined };
      } else if (action === "paid") {
        const msg = (extra && extra.getAttribute) ? (extra.getAttribute("data-confirm") || "") : (extra || "");
        if (!confirm(msg || `Did you send the payout for claim #${id}?`)) return;
      }
      await dashAct(`/api/admin/claims/${id}/${action}`, body);
    }

    async function unmatchedAction(id, action) {
      const note = prompt(action === "refunded" ? "Note (optional):" : "Why ignore? (optional):", "");
      if (note === null) return;
      await dashAct(`/api/admin/unmatched/${id}/${action}`, { note });
    }

    async function refundAction(policyId) {
      if (!confirm(`Mark policy #${policyId} as refunded?`)) return;
      await dashAct(`/api/admin/refunds/${policyId}/refunded`, {});
    }

    async function checkNow() {
      await dashAct("/api/admin/check-now", {});
      setTimeout(loadDashboard, 5000);
    }

    async function dashAct(path, body) {
      try {
        const data = await adminFetch(path, body);
        document.getElementById("dash-message").textContent = data.message || data.error || "";
      } catch (e) {
        document.getElementById("dash-message").textContent = "Could not reach the server.";
      }
      loadDashboard();
      loadHistory();
    }

    renderPolicies();
    setInterval(() => { if (currentPlayerId) loadHistory(); }, 60000);
    setInterval(() => { if (adminToken) loadDashboard(); }, 60000);

    const header = document.querySelector("header");
    const apiDiv = document.createElement("div");
    apiDiv.className = "mt-6 flex flex-col sm:flex-row gap-2 justify-center items-center";
    apiDiv.innerHTML = `
      <input id="api-key" type="password" placeholder="Enter your Torn API key" class="px-4 py-2 rounded bg-slate-800 border border-slate-600 text-sm w-64 text-slate-100">
      <button onclick="validateApi()" class="bg-sky-600 hover:bg-sky-500 text-white font-bold py-2 px-4 rounded btn">Validate API</button>
    `;
    header.appendChild(apiDiv);

    const ownerDiv = document.createElement("div");
    ownerDiv.id = "owner-controls";
    ownerDiv.className = "hidden mt-3 flex justify-center items-center gap-2 text-sm text-slate-300";
    ownerDiv.innerHTML = `
      <span>Owner:</span>
      <button id="sales-toggle" onclick="toggleSales()" class="bg-amber-700 hover:bg-amber-600 text-white font-bold py-1 px-3 rounded btn">Sales: ON</button>
    `;
    header.appendChild(ownerDiv);
    loadSalesStatus();
  </script>
</body>
</html>
__OD_INSURANCE_EOF__
echo "Wrote index.html"

cat > app.py <<'__OD_INSURANCE_EOF__'
#!/usr/bin/env python3
"""OompaX's Torn City OD Insurance - Flask + SQLite backend for index.html.

Run the server:          python app.py            ->  http://localhost:5000  (PORT env var to change)
Production (Railway):    gunicorn -c gunicorn.conf.py app:app   (one worker + threads; see README-DEPLOY.md)
Confirm a payment:       python app.py confirm <policy_id>
Check payments + ODs:    python app.py poll       |  python app.py odcheck
Sales switch:            python app.py sales on | off | status
Owner lists/actions:     python app.py summary | claims [all] | unmatched [all] | refunds | overdoses
                         python app.py pay <claim_id> | reject|deny <claim_id> <reason>
                         python app.py approve <claim_id> [drug] [payout] [odx=on|off]
                         python app.py refund-unmatched <id> [note] | ignore-unmatched <id> [note] | refunded <policy_id>

Payment checking and overdose detection need OompaX's Torn API key (Limited access is enough), given either as
the environment variable TORN_OWNER_KEY or in owner_key.txt next to this file (chmod 600).
The key is never logged, never sent to the browser, and never served. Players' keys are never stored.

Data: od_insurance_v2.db in DATA_DIR (default: this folder; on Railway mount a volume and set DATA_DIR=/data),
or an explicit DB_PATH. Existing databases are migrated in place.
"""
import collections
import csv
import datetime
import hashlib
import io
import hmac
import html
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Flask, Response, jsonify, request, send_from_directory

# ----------------------------------------------------------------------------- config
# Server-side policy config, mirroring `const policies` in index.html.
# Keys are the page's policy ids. Cost in Xanax = base * multiplier.
# Client-sent duration/max_claims are ignored; these values are authoritative.
POLICIES = {
    "ecstasy":  {"base": 1,  "mults": [1, 2, 3, 4, 5], "hours": 2,   "message": "OD ECSTASY",  "max_claims": 1},
    "vicodin":  {"base": 1,  "mults": [1, 2],          "hours": 2,   "message": "OD VICODIN",  "max_claims": 1},
    "lsd":      {"base": 1,  "mults": [1, 2],          "hours": 2,   "message": "OD LSD",      "max_claims": 1},
    "stack48":  {"base": 2,  "mults": [1, 2, 3, 4],    "hours": 48,  "message": "OD STACK",    "max_claims": 2},
    "fulljump": {"base": 2,  "mults": [1, 2, 3, 4],    "hours": 72,  "message": "OD FULL",     "max_claims": 1},
    "weekly":   {"base": 10, "mults": [1, 2, 3],       "hours": 168, "message": "OD WEEKLY",   "max_claims": 2},
    "monthly":  {"base": 40, "mults": [1, 2],          "hours": 720, "message": "OD MONTHLY",  "max_claims": 4},
}
XANAX_TYPES = {"stack48", "fulljump", "weekly", "monthly"}  # policies covering Xanax
MESSAGE_TO_TYPE = {cfg["message"]: pid for pid, cfg in POLICIES.items()}

# Payouts per 1x multiplier, (Standard, Overdose X) - mirror standardPayout/odxPayout in index.html.
PAYOUTS = {
    "ecstasy": (20, 26), "vicodin": (30, 38), "lsd": (12, 16), "stack48": (11, 14),
    "fulljump": (7, 9), "weekly": (16, 20), "monthly": (16, 20),
}
FULLJUMP_ECSTASY_PAYOUT = (20, 24)  # ecstasyPayout / ecstasyOdxPayout in index.html
# Which drug overdoses each policy covers.
POLICY_DRUGS = {
    "ecstasy": {"ecstasy"}, "vicodin": {"vicodin"}, "lsd": {"lsd"},
    "stack48": {"xanax"}, "weekly": {"xanax"}, "monthly": {"xanax"}, "fulljump": {"xanax", "ecstasy"},
}
DRUGS = ("xanax", "ecstasy", "lsd", "vicodin")
CLAIM_DRUGS = DRUGS + ("other",)

# Torn overdose-event item names -> policy drug ids. Anything else is "other".
DRUG_ALIASES = {
    "xanax": "xanax", "ecstasy": "ecstasy", "lsd": "lsd", "vicodin": "vicodin",
    "cannabis": "other", "ketamine": "other", "opium": "other", "shrooms": "other",
    "speed": "other", "pcp": "other",
}
DRUG_DISPLAY = {"xanax": "Xanax", "ecstasy": "Ecstasy", "lsd": "LSD", "vicodin": "Vicodin"}
NOT_AN_OD_EVENT = ("That doesn't look like a Torn overdose event. Paste the event from your Events page "
                   "(for example: 'You overdosed on some Xanax going to the hospital...').")

OWNER_ID = 4504627            # OompaX: receives premiums; may use Test Purchase mode
PENDING_TTL = 24 * 3600       # unpaid pending policies lapse after 24h
EVENT_SLACK = 600             # a payment may arrive up to 10 min before the policy was registered
POLL_INTERVAL = 60            # background loop: payment check every minute
ON_DEMAND_MIN_GAP = 20        # min seconds between checks triggered by history requests
CLAIM_GRACE = 24 * 3600       # manual claims may be filed up to 24h after coverage ends (Key Rules)
CLAIM_CLOCK_SLACK = 300       # ±5 min clock/TCT tolerance around coverage start/end and filing window
STATS_FRESH_SECONDS = 60     # reuse a counters fetch less than a minute old (claim-time check)
OD_POLL_INTERVAL = 300        # each covered player's overdose counter is checked every 5 minutes
OD_PRE_END_WINDOW = 90        # extra check shortly before a policy ends, to narrow the end-of-coverage gap
OD_MAX_CALLS_PER_CYCLE = 20   # overdose checks per 60s loop (on top of 1 payment check)
OWNER_BUDGET_PER_MIN = 30     # hard cap on Torn calls made with the owner key (Torn allows 100/min)
ADMIN_TOKEN_TTL = 1800        # owner dashboard session, seconds
PAUSE_FIXED_SENTENCE = "Existing policies, payment checks, and claims continue to work normally."
DEFAULT_PAUSE_MESSAGE = "New policy sales are temporarily paused. " + PAUSE_FIXED_SENTENCE
# Earlier default wordings: if one is stored in the DB it is treated as the default and migrated on startup.
LEGACY_DEFAULT_PAUSE_MESSAGES = (
    DEFAULT_PAUSE_MESSAGE.replace("New policy sales", "Sales", 1),
    DEFAULT_PAUSE_MESSAGE.replace("New policy sales", "Sales", 1).replace(PAUSE_FIXED_SENTENCE, "Existing policies and claims are not affected."),
)
LOYALTY_WINDOW_DAYS = 90
LOYALTY_TIERS = [(20, 2), (10, 1)]  # (clean policies needed, bonus Xanax)

# Overdose X = Toleration > Overdosing upgrade X. Torn's API lists it in faction_perks as
# "+ 30% drug overdose risk reduction" (the wiki phrases it "Reduces overdose chance by 30%").
# Keep in sync with OVERDOSE_X_PATTERNS / OVERDOSE_X_MIN_PERCENT in index.html.
OVERDOSE_X_PATTERNS = [
    re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:drug\s+)?overdose\s+(?:risk|chance)\s+reduction", re.I),
    re.compile(r"overdose\s+(?:risk|chance)\s+by\s+(\d+(?:\.\d+)?)\s*%", re.I),
]
OVERDOSE_X_MIN_PERCENT = 30

TORN_V1 = "https://api.torn.com"
TORN_V2 = "https://api.torn.com/v2"
TORN_UA = "ODInsurance/1.0"     # the default urllib UA gets 403
TORN_COMMENT = "ODInsurance"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or BASE_DIR
DB_PATH = os.environ.get("DB_PATH") or os.path.join(DATA_DIR, "od_insurance_v2.db")
OWNER_KEY_FILE = os.path.join(BASE_DIR, "owner_key.txt")

STATUS_LABELS = {"active": "Active", "pending": "Pending payment", "expired": "Expired", "replaced": "Replaced",
                 "claimed": "Claimed (max claims used)", "unpaid": "Unpaid", "rejected": "Rejected"}
CLAIM_STATUS_LABELS = {"pending": "To pay", "needs_review": "Needs review", "paid": "Paid", "rejected": "Denied"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("od-insurance")
app = Flask(__name__, static_folder=None)
_poll_lock = threading.Lock()
_od_lock = threading.RLock()
_od_pass_lock = threading.Lock()   # one overdose pass at a time (poller vs. "check now")
_last_poll = 0.0
_last_od_poll = 0.0
_bg_lock = threading.Lock()
_bg_started = False
_bg_lock_file = None
_stats_api = "v2"              # switches to "v1" automatically if v2 personalstats stops working
_ADMIN_SECRET = (os.environ.get("ADMIN_SECRET") or os.urandom(32).hex()).encode()


class TornError(Exception):
    pass


class RateLimiter:
    """Sliding-window limiter: at most `limit` calls per `window` seconds."""

    def __init__(self, limit, window=60.0):
        self.limit, self.window = limit, window
        self.calls = collections.deque()
        self.lock = threading.Lock()

    def acquire(self, timeout=0.0):
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self.lock:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= self.window:
                    self.calls.popleft()
                if len(self.calls) < self.limit:
                    self.calls.append(now)
                    return True
                wait = self.window - (now - self.calls[0])
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 1.0) + 0.01)

    def used(self):
        with self.lock:
            now = time.monotonic()
            return sum(1 for t in self.calls if now - t < self.window)


OWNER_LIMITER = RateLimiter(OWNER_BUDGET_PER_MIN)


# ----------------------------------------------------------------------------- database
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def _add_columns(conn, table, columns):
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns:
        if name not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db():
    """Create tables, and migrate an existing od_insurance_v2.db in place (keeps old rows)."""
    d = os.path.dirname(DB_PATH)
    if d:
        os.makedirs(d, exist_ok=True)
    conn = db()
    with conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS policies (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id      INTEGER NOT NULL,
                player_name    TEXT,
                policy_type    TEXT NOT NULL,
                message        TEXT NOT NULL,
                premium        INTEGER NOT NULL,            -- Xanax amount
                xanax_sent     INTEGER NOT NULL,
                created_at     INTEGER NOT NULL,            -- unix seconds
                end_time       INTEGER NOT NULL DEFAULT 0,  -- 0 until paid
                max_claims     INTEGER NOT NULL,
                claims_used    INTEGER NOT NULL DEFAULT 0,
                replaced       INTEGER NOT NULL DEFAULT 0,
                has_overdose_x INTEGER NOT NULL DEFAULT 0   -- verified server-side
            );
            CREATE INDEX IF NOT EXISTS idx_pol_player ON policies(player_id);
            CREATE TABLE IF NOT EXISTS claims (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_id  INTEGER NOT NULL REFERENCES policies(id),
                player_id  INTEGER NOT NULL,
                event_text TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS processed_events (
                event_id     TEXT PRIMARY KEY,
                policy_id    INTEGER NOT NULL,
                event_time   INTEGER NOT NULL,
                event_text   TEXT,
                processed_at INTEGER NOT NULL
            );
            -- last seen public drug counters per player (owner-key personalstats)
            CREATE TABLE IF NOT EXISTS od_trackers (
                player_id  INTEGER PRIMARY KEY,
                overdoses  INTEGER NOT NULL,
                xanax      INTEGER, ecstasy INTEGER, lsd INTEGER, vicodin INTEGER, total INTEGER,
                checked_at INTEGER NOT NULL,
                source     TEXT
            );
            -- Immutable per-policy purchase baseline (total overdoses + taken counters for covered drugs).
            -- Torn exposes only one total overdose counter (overdosed/overdoses), not per-drug overdoses;
            -- 'per drug' means that total plus the drug's taken counter (xantaken, exttaken, lsdtaken, victaken).
            CREATE TABLE IF NOT EXISTS policy_snapshots (
                policy_id     INTEGER PRIMARY KEY REFERENCES policies(id),
                overdoses     INTEGER NOT NULL,
                xanax         INTEGER,
                ecstasy       INTEGER,
                lsd           INTEGER,
                vicodin       INTEGER,
                total         INTEGER,
                snapped_at    INTEGER NOT NULL,
                source        TEXT,          -- activation (official) / registration (fallback) / poll
                covered_drugs TEXT           -- JSON list of policy drug ids
            );
            -- one row per overdose counter increment: guarantees an overdose is never filed twice
            CREATE TABLE IF NOT EXISTS overdoses (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id    INTEGER NOT NULL,
                od_count     INTEGER NOT NULL,     -- the player's overdose counter after this overdose
                window_start INTEGER NOT NULL,     -- happened after this time ...
                window_end   INTEGER NOT NULL,     -- ... and no later than this time
                drug         TEXT,
                outcome      TEXT,                 -- claim_filed / needs_review / not_covered / max_claims / unverified
                claim_id     INTEGER,
                policy_id    INTEGER,
                note         TEXT,
                detected_at  INTEGER NOT NULL,
                UNIQUE (player_id, od_count)
            );
            -- Xanax (or OD-message items) received that matched no pending policy
            CREATE TABLE IF NOT EXISTS unmatched_payments (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id    TEXT NOT NULL UNIQUE,
                sender_id   INTEGER,
                sender_name TEXT,
                item        TEXT,
                qty         INTEGER,
                message     TEXT,
                event_time  INTEGER NOT NULL,
                raw_text    TEXT,
                reason      TEXT,
                status      TEXT NOT NULL DEFAULT 'open',   -- open / refunded / ignored
                note        TEXT,
                created_at  INTEGER NOT NULL,
                resolved_at INTEGER
            );
        """)
        _add_columns(conn, "policies", [
            ("status", "TEXT"), ("paid_at", "INTEGER"), ("duration_hours", "INTEGER"), ("note", "TEXT"),
            ("has_overdose_x", "INTEGER NOT NULL DEFAULT 0"), ("test_mode", "INTEGER NOT NULL DEFAULT 0"),
            ("refund_status", "TEXT"), ("refunded_at", "INTEGER"),
            ("faction_id", "INTEGER"), ("faction_name", "TEXT"), ("odx_detected_at", "INTEGER")])
        _add_columns(conn, "claims", [
            ("source", "TEXT"), ("drug", "TEXT"), ("od_count", "INTEGER"), ("window_start", "INTEGER"),
            ("od_time", "INTEGER"), ("payout", "INTEGER"), ("payout_json", "TEXT"), ("note", "TEXT"),
            ("reason", "TEXT"), ("reviewed_at", "INTEGER"), ("paid_at", "INTEGER"),
            ("manual_ack", "INTEGER NOT NULL DEFAULT 0"), ("manual_text", "TEXT"),
            ("verify_verdict", "TEXT"), ("verify_json", "TEXT")])
        conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_policy ON claims(policy_id)")
        ensure_indexes(conn)
        # Rows from before payment tracking were created instantly active.
        conn.execute("""UPDATE policies SET status = CASE WHEN replaced = 1 THEN 'replaced' ELSE 'active' END,
                               paid_at = created_at WHERE status IS NULL""")
        for legacy in LEGACY_DEFAULT_PAUSE_MESSAGES:
            conn.execute("UPDATE settings SET value = ? WHERE key = 'pause_message' AND value = ?",
                         (DEFAULT_PAUSE_MESSAGE, legacy))
        for pid, cfg in POLICIES.items():
            conn.execute("UPDATE policies SET duration_hours = ? WHERE duration_hours IS NULL AND policy_type = ?",
                         (cfg["hours"], pid))
        # Claims from before automatic detection were never checked: send them to owner review.
        conn.execute("""UPDATE claims SET source = 'manual', status = CASE WHEN status = 'pending' THEN 'needs_review'
                               ELSE status END, note = COALESCE(note, 'Filed before automatic detection; please review.')
                        WHERE source IS NULL""")
        # Unmatched-payment recording starts now (minus a day): old gifts in the event log are not listed.
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('unmatched_since', ?)",
                     (str(int(time.time()) - 86400),))
        conn.execute("ANALYZE")
    conn.close()


# Indexes covering the poller, owner search/filters, reports and exports.
# CREATE INDEX IF NOT EXISTS is safe to re-run on an existing od_insurance_v2.db.
# policy_snapshots.policy_id and od_trackers.player_id are already primary keys.
INDEX_SQL = [
    # policies: player lookups, case-insensitive name search, type/status, status+time
    "CREATE INDEX IF NOT EXISTS idx_pol_player ON policies(player_id)",
    "CREATE INDEX IF NOT EXISTS idx_pol_player_name ON policies(player_name COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_pol_type_status ON policies(policy_type, status)",
    "CREATE INDEX IF NOT EXISTS idx_pol_status_created ON policies(status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_pol_status_paid ON policies(status, paid_at)",
    "CREATE INDEX IF NOT EXISTS idx_pol_status_end ON policies(status, end_time)",
    "CREATE INDEX IF NOT EXISTS idx_pol_status_refund ON policies(status, refund_status)",
    # claims: by policy, player, status + created / od_time / paid_at
    "CREATE INDEX IF NOT EXISTS idx_claims_policy ON claims(policy_id)",
    "CREATE INDEX IF NOT EXISTS idx_claims_player ON claims(player_id)",
    "CREATE INDEX IF NOT EXISTS idx_claims_status_created ON claims(status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_claims_status_odtime ON claims(status, od_time)",
    "CREATE INDEX IF NOT EXISTS idx_claims_status_paid ON claims(status, paid_at)",
    # unmatched payments: open list is status + event_time; sender search
    "CREATE INDEX IF NOT EXISTS idx_unmatched_status_time ON unmatched_payments(status, event_time)",
    "CREATE INDEX IF NOT EXISTS idx_unmatched_sender ON unmatched_payments(sender_id)",
    # overdoses / processed events used by the poller and the dashboard log
    "CREATE INDEX IF NOT EXISTS idx_overdoses_player_time ON overdoses(player_id, detected_at)",
    "CREATE INDEX IF NOT EXISTS idx_processed_policy ON processed_events(policy_id)",
]


def ensure_indexes(conn):
    """Create the query-plan indexes if missing. Idempotent."""
    for sql in INDEX_SQL:
        conn.execute(sql)


def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r["value"] if r and r["value"] is not None else default


def get_sales(conn):
    """Return (sales_open, pause_message). Sales are open unless the owner turned them off."""
    vals = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM settings WHERE key IN ('sales_open', 'pause_message')")}
    message = vals.get("pause_message") or DEFAULT_PAUSE_MESSAGE
    if PAUSE_FIXED_SENTENCE not in message:  # always shown, never duplicated
        message = f"{message.rstrip()} {PAUSE_FIXED_SENTENCE}"
    return vals.get("sales_open", "1") != "0", message


def set_sales(conn, sales_open, message=None):
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('sales_open', ?)", ("1" if sales_open else "0",))
    if message is not None:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('pause_message', ?)",
                     (str(message).strip()[:300] or DEFAULT_PAUSE_MESSAGE,))


def status_of(r, now):
    s = r["status"]
    if s == "pending":
        return "unpaid" if now >= r["created_at"] + PENDING_TTL else "pending"
    if s == "active":
        if r["claims_used"] >= r["max_claims"]:
            return "claimed"
        return "active" if r["end_time"] > now else "expired"
    return s or "expired"


def claimable(r, now):
    """A manual claim may be filed while covered, or up to 24h after coverage ended, if claims are left."""
    return (r["status"] == "active" and r["claims_used"] < r["max_claims"]
            and r["end_time"] and now < r["end_time"] + CLAIM_GRACE)


def check_rules(conn, player_id, policy_type, now, exclude_id=None):
    """Return an error message if buying/activating policy_type now breaks a rule, else None."""
    rows = conn.execute("SELECT * FROM policies WHERE player_id = ? AND status = 'active'", (player_id,)).fetchall()
    live = [r for r in rows if r["id"] != exclude_id and status_of(r, now) == "active"]
    if policy_type == "ecstasy":
        # Full Happy Jump already covers the final Ecstasy: a second Ecstasy policy would insure the same dose twice.
        if any(r["policy_type"] == "fulljump" for r in live):
            return "You already have an active Full Happy Jump policy, which covers the final Ecstasy."
        return None
    if policy_type not in XANAX_TYPES:
        return None  # Vicodin/LSD are independent
    others = [r for r in live if r["policy_type"] in XANAX_TYPES and r["policy_type"] != policy_type]
    if policy_type == "fulljump" and others:
        return "Full Happy Jump is only available if you have no other Xanax policy active."
    longer = [r for r in others if POLICIES[r["policy_type"]]["hours"] > POLICIES[policy_type]["hours"]]
    if longer:
        return (f"You already have a longer Xanax policy active ({longer[0]['policy_type']}); "
                "a shorter one cannot replace it.")
    return None


def activate(conn, row, paid_at, now):
    """Turn a pending policy into an active one (rules applied now). Returns (ok, message)."""
    problem = check_rules(conn, row["player_id"], row["policy_type"], now, exclude_id=row["id"])
    if problem:
        # The Xanax was received, so record when: the policy shows up in the owner's refund list.
        conn.execute("UPDATE policies SET status = 'rejected', note = ?, paid_at = ? WHERE id = ?",
                     (problem, paid_at, row["id"]))
        log.warning("Policy %s paid but rejected: %s", row["id"], problem)
        return False, problem
    conn.execute("""UPDATE policies SET status = 'replaced', replaced = 1
                    WHERE player_id = ? AND policy_type = ? AND status = 'active' AND id != ? AND end_time > ?""",
                 (row["player_id"], row["policy_type"], row["id"], now))
    hours = row["duration_hours"] or POLICIES[row["policy_type"]]["hours"]
    conn.execute("UPDATE policies SET status = 'active', paid_at = ?, end_time = ?, note = NULL WHERE id = ?",
                 (paid_at, paid_at + hours * 3600, row["id"]))
    return True, "activated"


def expire_unpaid(conn, now):
    conn.execute("UPDATE policies SET status = 'unpaid' WHERE status = 'pending' AND created_at <= ?",
                 (now - PENDING_TTL,))


# ----------------------------------------------------------------------------- loyalty and payouts
def loyalty_at(conn, player_id, at, exclude_policy=None):
    """(clean policies in the 90 days before `at`, bonus Xanax). Clean = paid, ended, no non-rejected claim."""
    clean = conn.execute(
        """SELECT COUNT(*) FROM policies p
           WHERE p.player_id = ? AND p.status = 'active' AND p.created_at >= ?
             AND p.end_time > 0 AND p.end_time <= ? AND p.id != ?
             AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.policy_id = p.id AND c.status != 'rejected')""",
        (player_id, at - LOYALTY_WINDOW_DAYS * 86400, at, exclude_policy or -1)).fetchone()[0]
    return clean, next((b for need, b in LOYALTY_TIERS if clean >= need), 0)


def _policy_field(policy, key, default=None):
    """Read a column from a sqlite Row or dict without KeyError on older rows."""
    try:
        if hasattr(policy, "keys") and key in policy.keys():
            val = policy[key]
            return default if val is None else val
    except Exception:
        pass
    if isinstance(policy, dict):
        return policy.get(key, default)
    return default


def calc_payout(conn, policy, drug, at, odx=None):
    """Server-side payout for one claim. Returns (total, breakdown dict).
    `odx` is an optional owner override (True/False); otherwise the purchase flag is used.
    The breakdown always includes both the standard and Overdose X totals."""
    ptype = policy["policy_type"]
    base = POLICIES[ptype]["base"]
    mult = max(1, int(policy["premium"]) // base)
    policy_odx = bool(_policy_field(policy, "has_overdose_x", 0))
    use_odx = policy_odx if odx is None else bool(odx)
    fulljump_ecstasy = ptype == "fulljump" and drug == "ecstasy"
    std, odx_amt = FULLJUMP_ECSTASY_PAYOUT if fulljump_ecstasy else PAYOUTS[ptype]
    per = odx_amt if use_odx else std
    clean, bonus = loyalty_at(conn, policy["player_id"], at, exclude_policy=policy["id"])
    total = per * mult + bonus
    std_total = std * mult + bonus
    odx_total = odx_amt * mult + bonus
    odx_at = _policy_field(policy, "odx_detected_at") or (_policy_field(policy, "created_at") if policy_odx else None)
    return total, {
        "policy_type": ptype, "drug": drug, "premium": policy["premium"], "multiplier": mult,
        "payout_kind": "overdose_x" if use_odx else "standard", "per_multiplier": per,
        "fulljump_ecstasy": fulljump_ecstasy, "base_total": per * mult,
        "loyalty_clean_policies": clean, "loyalty_bonus": bonus, "total": total,
        "has_overdose_x": use_odx, "odx_at_purchase": policy_odx, "odx_detected_at": odx_at,
        "odx_source": ("detected at purchase" if policy_odx else "not detected at purchase"),
        "odx_override": None if odx is None else use_odx,
        "standard_total": std_total, "odx_total": odx_total,
        "faction_id_at_purchase": _policy_field(policy, "faction_id"),
        "faction_name_at_purchase": _policy_field(policy, "faction_name"),
        "formula": f"{per} x {mult}{' (Full Happy Jump Ecstasy)' if fulljump_ecstasy else ''}"
                   f"{' (Overdose X)' if use_odx else ''} + {bonus} loyalty = {total}",
    }


def parse_odx_flag(val):
    """Parse an Overdose X on/off override. Returns True, False, or None (keep). Raises ValueError."""
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(int(val))
    s = str(val).strip().lower().replace("--", "")
    if s.startswith("odx="):
        s = s[4:]
    if s in ("on", "yes", "true", "1"):
        return True
    if s in ("off", "no", "false", "0"):
        return False
    raise ValueError("Overdose X override must be on or off.")


# ----------------------------------------------------------------------------- Torn API
def torn_request(url, params, key, owner_budget=False, budget_timeout=0.0):
    """GET a Torn API URL. Always sends User-Agent ODInsurance/1.0 and comment=ODInsurance.
    Calls made with the owner key share a 30/minute budget."""
    key = str(key or "").strip()
    if not key.isalnum() or len(key) != 16:
        raise TornError("API key must be 16 letters/numbers.")
    if owner_budget or key == (load_owner_key() or ""):
        if not OWNER_LIMITER.acquire(budget_timeout):
            raise TornError("Owner key rate budget reached; will retry shortly.")
    q = dict(params or {})
    q["comment"] = TORN_COMMENT
    q["key"] = key
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(q, safe=',')}", headers={"User-Agent": TORN_UA})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8"))
        except Exception:
            raise TornError(f"Could not reach the Torn API (HTTP {e.code}).")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise TornError(f"Could not reach the Torn API ({type(e).__name__}).")  # never include the URL/key
    if isinstance(data, dict) and "error" in data:
        e = data["error"]
        raise TornError(f"Torn API error: {e.get('error', e) if isinstance(e, dict) else e}")
    if not isinstance(data, dict):
        raise TornError("Unexpected response from the Torn API.")
    return data


def torn_get(selections, key):
    """v1 user selections for the key's owner."""
    return torn_request(f"{TORN_V1}/user/", {"selections": selections}, key)


def collect_perks(data):
    """All perk strings from a Torn user response (v1 *_perks arrays, or a v2-style perks object)."""
    out = []
    for k, v in data.items():
        if k.endswith("_perks") and isinstance(v, list):
            out += [str(x) for x in v]
    p = data.get("perks")
    if isinstance(p, dict):
        for v in p.values():
            if isinstance(v, list):
                out += [str(x) for x in v]
    elif isinstance(p, list):
        out += [str(x) for x in p]
    return out


def has_overdose_x(data):
    for perk in collect_perks(data):
        for pat in OVERDOSE_X_PATTERNS:
            m = pat.search(perk)
            if m and float(m.group(1)) >= OVERDOSE_X_MIN_PERCENT:
                return True
    return False


def parse_faction(data):
    """Extract (faction_id or None, faction_name or None) from a v1 or v2 user response."""
    if not isinstance(data, dict):
        return None, None
    prof = data.get("profile") if isinstance(data.get("profile"), dict) else data
    fac = prof.get("faction") if isinstance(prof, dict) else None
    fid = fname = None
    if isinstance(fac, dict):
        fid = to_int(fac.get("faction_id") if fac.get("faction_id") is not None else fac.get("id"))
        fname = fac.get("faction_name") or fac.get("name")
    if not fid:
        fid = to_int(prof.get("faction_id") if isinstance(prof, dict) else None) or to_int(data.get("faction_id"))
    if fid == 0:
        fid = None
    if fname:
        fname = str(fname).strip() or None
    return fid, fname


def torn_user(api_key):
    """Return (player_id, name, has_overdose_x, (faction_id, faction_name)) for a player's key."""
    data = torn_get("basic,perks,profile", api_key)
    if "player_id" not in data:
        raise TornError("Unexpected response from the Torn API.")
    return int(data["player_id"]), data.get("name"), has_overdose_x(data), parse_faction(data)


# Best page to start a one-sided item transfer or a trade with a chosen player.
# Torn documents no URL that prefills the item or quantity; trade.php does pre-select the player.
TRADE_START_URL = "https://www.torn.com/trade.php#step=start&userID={id}"
_faction_cache = {}  # player_id -> (ok, payload, fetched_at); payload is (fid, fname) or an error string


def send_xanax_info(player_id, player_name, amount):
    """Dashboard/CLI helper: 'Send N Xanax to Name [id]' plus the trade URL and copy fields."""
    amount = int(amount or 0)
    pid = int(player_id)
    name = player_name or "?"
    line = f"Send {amount} Xanax to {name} [{pid}]"
    return {
        "send_line": line,
        "send_url": TRADE_START_URL.format(id=pid),
        "profile_url": _profile(pid),
        "send_amount": amount,
        "send_player_id": pid,
        "send_player_name": name,
        "confirm_paid": f"Did you send {amount} Xanax to {name} [{pid}]?",
    }


def fetch_player_faction(player_id, key=None):
    """Public faction of a player, using the owner key. Raises TornError on API failure.

    The owner key can read /user/{{id}}/profile (public faction_id) and /faction/{{id}}/basic
    (name). It cannot read another faction's perks: v2 /faction/upgrades requires faction
    API access and is only for the key holder's own faction (there is no /faction/{{id}}/upgrades).
    """
    key = key or load_owner_key()
    if not key:
        raise TornError("No owner key configured.")
    last_error = None
    data = None
    try:
        data = torn_request(f"{TORN_V2}/user/{int(player_id)}/profile", {}, key,
                            owner_budget=True, budget_timeout=2)
    except TornError as e:
        last_error = e
        try:
            data = torn_request(f"{TORN_V1}/user/{int(player_id)}", {"selections": "profile"}, key,
                                owner_budget=True, budget_timeout=2)
        except TornError as e2:
            raise e2 from last_error
    fid, fname = parse_faction(data)
    if fid and not fname:
        try:
            basic = torn_request(f"{TORN_V2}/faction/{int(fid)}/basic", {}, key,
                                 owner_budget=True, budget_timeout=2)
            b = basic.get("basic") if isinstance(basic.get("basic"), dict) else basic
            fname = b.get("name") or fname
        except TornError:
            pass
    return fid, fname


def read_player_faction(player_id, now=None, force=False):
    """Cached public faction lookup. Returns ((faction_id, faction_name), error_or_None)."""
    now = now or int(time.time())
    cached = _faction_cache.get(player_id)
    if cached and not force and now - cached[2] <= STATS_FRESH_SECONDS:
        ok, payload, _ = cached
        return (payload, None) if ok else (None, payload)
    try:
        fac = fetch_player_faction(player_id)
        _faction_cache[player_id] = (True, fac, now)
        return fac, None
    except Exception as e:
        _faction_cache[player_id] = (False, str(e), now)
        return None, str(e)


def prefetch_player_faction(player_id, now=None):
    """Best-effort prefetch so a later claim write does not have to call Torn under the DB lock."""
    try:
        read_player_faction(player_id, now=now or int(time.time()), force=False)
    except Exception:
        log.exception("Faction prefetch for player %s failed", player_id)


def check_odx_at_claim(policy, faction=None, fetch_error=None):
    """If the policy has Overdose X, confirm the player is still in the same faction.

    Returns (ok, note, info). ok=False means send the claim to needs_review with
    the note 'Overdose X may no longer apply'. Membership is all we can verify with
    the owner key; faction perk text is not available for another player's faction.
    """
    stored_id = _policy_field(policy, "faction_id")
    stored_name = _policy_field(policy, "faction_name")
    odx_at = _policy_field(policy, "odx_detected_at") or (
        _policy_field(policy, "created_at") if _policy_field(policy, "has_overdose_x") else None)
    info = {
        "purchase_faction_id": stored_id, "purchase_faction_name": stored_name,
        "claim_faction_id": None, "claim_faction_name": None,
        "odx_at_purchase": bool(_policy_field(policy, "has_overdose_x", 0)),
        "odx_detected_at": odx_at, "odx_check": "not_applicable",
    }
    if not _policy_field(policy, "has_overdose_x"):
        return True, None, info
    if fetch_error or faction is None:
        info["odx_check"] = "lookup_failed"
        info["fetch_error"] = str(fetch_error) if fetch_error else "faction lookup failed"
        return False, "Overdose X may no longer apply", info
    fid, fname = faction if isinstance(faction, (tuple, list)) else (faction, None)
    info["claim_faction_id"] = fid
    info["claim_faction_name"] = fname
    if not fid:
        info["odx_check"] = "no_faction"
        return False, "Overdose X may no longer apply", info
    if not stored_id:
        info["odx_check"] = "no_purchase_faction"
        return False, "Overdose X may no longer apply", info
    if int(fid) != int(stored_id):
        info["odx_check"] = "faction_changed"
        return False, "Overdose X may no longer apply", info
    info["odx_check"] = "same_faction"
    return True, None, info


def apply_odx_check(status, note, breakdown, policy, faction=None, fetch_error=None):
    """Attach the claim-time Overdose X check to the payout breakdown; may send to needs_review."""
    ok, odx_note, info = check_odx_at_claim(policy, faction=faction, fetch_error=fetch_error)
    breakdown = dict(breakdown or {})
    breakdown["odx_check"] = info
    if not ok:
        note = ((note + " ") if note else "") + odx_note
        if not note.endswith("."):
            note += "."
        status = "needs_review"
    return status, note, breakdown


def format_odx_summary(breakdown):
    """One-line Overdose X status for the dashboard and CLI."""
    if not breakdown:
        return ""
    chk = breakdown.get("odx_check") or {}
    when = breakdown.get("odx_detected_at") or chk.get("odx_detected_at")
    when_s = f"{format_tct(when)} TCT" if when else "purchase"
    if breakdown.get("odx_at_purchase"):
        src = f"detected at purchase ({when_s})"
    else:
        src = "not detected at purchase"
    use = "on" if breakdown.get("has_overdose_x") else "off"
    if breakdown.get("odx_override") is not None:
        use += " (owner override)"
    parts = [f"Overdose X: {use} ({src})"]
    check = chk.get("odx_check")
    fid, fname = chk.get("claim_faction_id"), chk.get("claim_faction_name") or ""
    if check == "same_faction":
        parts.append(f"claim-time faction {fname} [{fid}] matches purchase".strip())
    elif check == "faction_changed":
        parts.append(f"faction changed from {chk.get('purchase_faction_id')} to {fid}; "
                     "Overdose X may no longer apply")
    elif check == "no_faction":
        parts.append("player has no faction at claim time; Overdose X may no longer apply")
    elif check == "lookup_failed":
        parts.append("could not re-read the player's faction; Overdose X may no longer apply")
    elif check == "no_purchase_faction":
        parts.append("no faction was stored at purchase; Overdose X may no longer apply")
    std, ox = breakdown.get("standard_total"), breakdown.get("odx_total")
    if std is not None and ox is not None and std != ox:
        parts.append(f"standard payout {std} / Overdose X {ox}")
    return ". ".join(parts) + "."


def load_owner_key():
    key = os.environ.get("TORN_OWNER_KEY", "").strip()
    if not key and os.path.exists(OWNER_KEY_FILE):
        with open(OWNER_KEY_FILE, encoding="utf-8") as f:
            key = f.read().strip()
    return key or None


def fetch_owner_events(key):
    """OompaX's recent events: {event_id: {"timestamp": int, "event": str}}."""
    events = torn_request(f"{TORN_V1}/user/", {"selections": "events"}, key, owner_budget=True,
                          budget_timeout=5).get("events") or {}
    if isinstance(events, list):  # tolerate list form
        events = {str(e.get("id", i)): e for i, e in enumerate(events)}
    return events


# v1 personalstats names -> our names
_V1_STATS = {"overdosed": "overdoses", "xantaken": "xanax", "exttaken": "ecstasy", "lsdtaken": "lsd",
             "victaken": "vicodin", "drugsused": "total"}


def parse_drug_stats(data):
    """Normalise a personalstats response (v2 cat=drugs, v1 stat=..., or v2 stat list) to
    {overdoses, xanax, ecstasy, lsd, vicodin, total}. Raises TornError if the overdose counter is missing."""
    ps = data.get("personalstats") if isinstance(data, dict) else None
    out = {k: None for k in ("overdoses",) + DRUGS + ("total",)}
    if isinstance(ps, dict) and isinstance(ps.get("drugs"), dict):          # v2 ?cat=drugs
        d = ps["drugs"]
        for k in out:
            out[k] = d.get(k)
    elif isinstance(ps, dict):                                               # v1 ?stat=overdosed,...
        for src, dst in _V1_STATS.items():
            out[dst] = ps.get(src)
    elif isinstance(ps, list):                                               # v2 ?stat=... list form
        for item in ps:
            if isinstance(item, dict) and item.get("name") in _V1_STATS:
                out[_V1_STATS[item["name"]]] = item.get("value")
    for k, v in list(out.items()):
        try:
            out[k] = int(v) if v is not None else None
        except (TypeError, ValueError):
            out[k] = None
    if out["overdoses"] is None:
        raise TornError("Unexpected personal stats response (no overdose counter).")
    return out


def fetch_drug_stats(player_id, key, budget_timeout=20.0):
    """Public drug counters for ANY player, read with the owner key.
    Primary: v2 /user/{id}/personalstats?cat=drugs (one call, all counters). Fallback: v1 personalstats with stat=."""
    global _stats_api
    attempts = ["v2", "v1"] if _stats_api == "v2" else ["v1", "v2"]
    last = None
    for api in attempts:
        try:
            if api == "v2":
                data = torn_request(f"{TORN_V2}/user/{int(player_id)}/personalstats", {"cat": "drugs"}, key,
                                    owner_budget=True, budget_timeout=budget_timeout)
            else:
                data = torn_request(f"{TORN_V1}/user/{int(player_id)}",
                                    {"selections": "personalstats", "stat": ",".join(_V1_STATS)}, key,
                                    owner_budget=True, budget_timeout=budget_timeout)
            stats = parse_drug_stats(data)
            if api != _stats_api:
                log.warning("Personal stats: switching to Torn API %s", api)
                _stats_api = api
            stats["source"] = api
            return stats
        except TornError as e:
            last = e
            msg = str(e).lower()
            if any(s in msg for s in ("incorrect key", "too many", "rate budget", "could not reach",
                                      "incorrect id", "key")):
                raise  # not an API-shape problem: don't burn a second call
    raise last


# ----------------------------------------------------------------------------- payment events
_RX_YOU_WERE_SENT = re.compile(
    r"^you were sent (?P<qty>[\d,]+\s*x|an?|some|one) (?P<item>.+?) from (?P<sender>.+?)"
    r"(?:\s+with the message:?\s*(?P<msg>.*))?$", re.I | re.S)
_RX_SENT_TO_YOU = re.compile(
    r"^(?P<sender>.+?) sent (?P<qty>[\d,]+\s*x|an?|some|one) (?P<item>.+?) to you"
    r"(?:\s+with the message:?\s*(?P<msg>.*))?$", re.I | re.S)


def normalize_message(msg):
    msg = re.sub(r"\s+", " ", html.unescape(msg or "")).strip()
    msg = msg.strip("\"'\u201c\u201d\u2018\u2019 ").rstrip(".!").strip()
    return msg.upper()


def parse_receive_event(raw):
    """Parse a Torn 'item received' event. Returns dict(sender_id, sender_name, item, qty, message) or None.

    Handles e.g. 'You were sent 4x Xanax from <a href=...XID=123>Name</a> with the message: OD STACK'
    and 'Name sent 4x Xanax to you with the message: OD STACK'. qty is None for 'some'.
    """
    if not raw:
        return None
    xid = re.search(r"XID=(\d+)", raw)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw))).strip()
    m = _RX_YOU_WERE_SENT.match(text) or _RX_SENT_TO_YOU.match(text)
    if not m:
        return None
    q = m.group("qty").lower().replace(",", "").replace(" ", "")
    qty = int(q[:-1]) if q.endswith("x") else (1 if q in ("a", "an", "one") else None)
    sender = m.group("sender").strip()
    item = m.group("item").strip()
    msg = m.group("msg")
    if msg is None:
        sender, item = sender.rstrip("."), item.rstrip(".")
    return {"sender_id": int(xid.group(1)) if xid else None, "sender_name": sender, "item": item,
            "qty": qty, "message": normalize_message(msg) if msg is not None else None}


# ----------------------------------------------------------------------------- overdose events (manual Claim Bot)
# Real examples from OompaX's Events page (TCT = UTC, day-first date):
#   "16:20:25 - 14/11/26 You overdosed on some Xanax going to the hospital for 83h 20m and losing 750 energy, 4 nerve and 2,675 happiness"
#   "12:37:03 - 10/11/26 You overdosed on some Xanax going to the hospital for 83h 20m and losing 250 energy, 42 nerve and 2,675 happiness"
_RX_TCT = re.compile(
    r"(?P<h>\d{1,2}):(?P<min>\d{2}):(?P<s>\d{2})\s*[-–—]\s*(?P<d>\d{1,2})/(?P<mo>\d{1,2})/(?P<y>\d{2,4})")
_RX_OD_START = re.compile(r"you overdosed on\b", re.I)
_RX_OD_QTY = re.compile(r"^(?P<qty>[\d,]+\s*x|an?|some|one)\s+", re.I)
_RX_HOSP_PART = re.compile(r"(\d+)\s*(days?|hours?|minutes?|mins?|seconds?|secs?|[dhms])\b", re.I)
_RX_LOSS_PART = re.compile(r"([\d,]+)\s*(energy|nerve|happiness)\b", re.I)
_HOSP_UNIT = {"d": 86400, "day": 86400, "days": 86400, "h": 3600, "hour": 3600, "hours": 3600,
              "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
              "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1}


def format_tct(ts):
    """HH:MM:SS - DD/MM/YY in Torn City Time (UTC), matching the Events page."""
    return time.strftime("%H:%M:%S - %d/%m/%y", time.gmtime(int(ts))) if ts else None


def parse_tct_timestamp(raw):
    """Parse '16:20:25 - 14/11/26' (TCT/UTC, day first). 2-digit years are 2000+. None if invalid."""
    m = _RX_TCT.search(raw or "")
    if not m:
        return None
    y = int(m.group("y"))
    if y < 100:
        y += 2000
    try:
        dt = datetime.datetime(y, int(m.group("mo")), int(m.group("d")),
                               int(m.group("h")), int(m.group("min")), int(m.group("s")),
                               tzinfo=datetime.timezone.utc)
    except ValueError:
        return None
    return int(dt.timestamp())


def _comma_int(v):
    try:
        return int(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _hospital_seconds(text):
    if not text:
        return None
    total, found = 0, False
    for n, unit in _RX_HOSP_PART.findall(text):
        total += int(n) * _HOSP_UNIT[unit.lower()]
        found = True
    return total if found else None


def _normalize_od_item(item):
    words = re.sub(r"\s+", " ", (item or "").strip().strip(".,;:!") ).strip()
    if not words:
        return None, None
    key = words.lower()
    if key in DRUG_ALIASES:
        return DRUG_ALIASES[key], words
    # multi-word names: try the first word (e.g. "Xanax pills")
    first = words.split()[0].lower()
    if first in DRUG_ALIASES:
        return DRUG_ALIASES[first], words
    return "other", words


def parse_overdose_events(raw):
    """Parse one or more Torn 'You overdosed on ...' events from a pasted log.

    Returns a list of dicts: od_time (unix, TCT/UTC, or None), drug, item, qty, hospital_seconds,
    energy, nerve, happiness, raw. Empty list if no overdose event is present.
    Timestamps may sit on the line above the event; extra whitespace and HTML are ignored.
    """
    if not raw:
        return []
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(raw)))).strip()
    starts = [m.start() for m in _RX_OD_START.finditer(text)]
    out = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        body = text[start:end].strip().rstrip(".,;:")
        rest = _RX_OD_START.sub("", body, count=1).strip()  # after "You overdosed on"
        qty = None
        qm = _RX_OD_QTY.match(rest)
        if qm:
            q = qm.group("qty").lower().replace(",", "").replace(" ", "")
            qty = int(q[:-1]) if q.endswith("x") else (1 if q in ("a", "an", "one") else None)
            rest = rest[qm.end():]
        hm = re.search(r"\s+going to the hospital(?:\s+for\s+(.*?))?(?=\s+and losing\b|$)", rest, re.I)
        lm = re.search(r"\s+and losing\s+(.*?)$", rest, re.I)
        hosp = hm.group(1) if hm else None
        loss = lm.group(1) if lm else None
        cut = min((m.start() for m in (hm, lm) if m), default=None)
        if cut is not None:
            rest = rest[:cut]
        drug, item = _normalize_od_item(rest)
        if not item:
            continue
        losses = {k: _comma_int(n) for n, k in _RX_LOSS_PART.findall(loss or "")}
        # timestamp: immediately before "You overdosed", including a time left on the previous line
        before = text[max(0, start - 80):start]
        od_time = parse_tct_timestamp(before)
        out.append({
            "od_time": od_time, "drug": drug, "item": item, "qty": qty,
            "hospital_seconds": _hospital_seconds(hosp),
            "energy": losses.get("energy"), "nerve": losses.get("nerve"), "happiness": losses.get("happiness"),
            "raw": (before[-40:] + body)[:300],
        })
    return out


def parse_overdose_event(raw):
    """The last overdose event in the paste, or None. Prefer parse_overdose_events + choose_overdose_event."""
    evs = parse_overdose_events(raw)
    return evs[-1] if evs else None


def in_coverage(policy, od_time, slack=None):
    """True if od_time falls in [paid_at, end_time], allowing a few minutes of clock slack."""
    slack = CLAIM_CLOCK_SLACK if slack is None else slack
    paid, end = policy["paid_at"], policy["end_time"]
    if not od_time or not paid or not end:
        return False
    return paid - slack <= od_time <= end + slack


def choose_overdose_event(events, policy, now=None):
    """If several events were pasted, pick the one this policy covers (right drug, in coverage if dated).
    If more than one matches, or none do, pick the latest dated event, else the last in the paste."""
    if not events:
        return None
    covered = POLICY_DRUGS.get(policy["policy_type"], set()) if policy is not None else set()

    def relevant(e):
        if e.get("drug") and e["drug"] not in covered:
            return False
        if e.get("od_time") is not None and policy is not None and not in_coverage(policy, e["od_time"]):
            return False
        return True

    pool = [e for e in events if relevant(e)] or list(events)
    dated = [e for e in pool if e.get("od_time") is not None]
    return max(dated, key=lambda e: e["od_time"]) if dated else pool[-1]


def assess_manual_claim(policy, parsed, now):
    """Validate a parsed overdose against a policy. Returns (ok, error).
    ok=False means reject the request without saving a claim.

    Out-of-coverage and wrong-drug pastes are rejected (not saved as needs_review): they would use up a
    claim on a policy that does not cover them. A few minutes of clock slack is allowed around the
    coverage window. A paste with no timestamp is accepted (caller still checks claimable) and stored
    as needs_review, because the time cannot be verified.
    """
    if not parsed:
        return False, NOT_AN_OD_EVENT
    drug, covered = parsed.get("drug"), POLICY_DRUGS.get(policy["policy_type"], set())
    if drug and drug not in covered:
        name = DRUG_DISPLAY.get(drug, parsed.get("item") or drug)
        return False, f"This event is an overdose on {name}, which this policy does not cover."
    t = parsed.get("od_time")
    if t is None:
        return True, None
    if t > now + CLAIM_CLOCK_SLACK:
        return False, "This overdose event is dated in the future."
    if now - t > CLAIM_GRACE + CLAIM_CLOCK_SLACK:
        return False, "Manual claims must be filed within 24 hours of the overdose."
    if not in_coverage(policy, t):
        return False, f"This overdose was at {format_tct(t)} TCT, which is outside this policy's coverage."
    return True, None


def find_matching_auto_claim(conn, policy_id, parsed, now):
    """An automatically filed claim for the same overdose, if any (so a manual paste does not double-count)."""
    rows = conn.execute("""SELECT * FROM claims WHERE policy_id = ? AND source IN ('auto', 'manual+auto')
                           AND status != 'rejected' ORDER BY id""", (policy_id,)).fetchall()
    t = parsed.get("od_time") if parsed else None
    if t:
        matches = []
        for r in rows:
            lo = r["window_start"]
            hi = r["od_time"] or r["created_at"]
            if r["od_time"] and abs(r["od_time"] - t) <= CLAIM_CLOCK_SLACK:
                matches.append(r)
            elif lo is not None and hi is not None and lo - CLAIM_CLOCK_SLACK <= t <= hi + CLAIM_CLOCK_SLACK:
                matches.append(r)
        if parsed.get("drug"):
            same = [r for r in matches if not r["drug"] or r["drug"] == parsed["drug"]]
            if same:
                matches = same
        return matches[-1] if matches else None
    # no timestamp: only link an auto claim that has not already been acknowledged
    recents = [r for r in rows if r["manual_ack"] == 0 and r["created_at"] >= now - CLAIM_GRACE - 3600]
    return recents[0] if recents else None


def _sender_clause(p):
    if p["sender_id"]:
        return "player_id = ?", p["sender_id"]
    return "LOWER(player_name) = LOWER(?)", p["sender_name"]


def explain_unmatched(conn, p, ptype, ts):
    """Human-readable reason why a received item matched no pending policy."""
    who, arg = _sender_clause(p)
    pend = conn.execute(f"SELECT * FROM policies WHERE status IN ('pending', 'unpaid') AND {who} ORDER BY id DESC",
                        (arg,)).fetchall()
    hint = f" (player has pending {pend[0]['policy_type']} policy #{pend[0]['id']}, message {pend[0]['message']})" if pend else ""
    if p["item"].lower() != "xanax":
        return f"{p['item']} sent instead of Xanax{hint}"
    if not p["message"]:
        return f"no message{hint}"
    if not ptype:
        return f"wrong message ({p['message'][:60]}){hint}"
    if not p["qty"]:
        return f"amount unclear in event{hint}"
    same = [r for r in pend if r["policy_type"] == ptype]
    in_window = [r for r in same if ts - PENDING_TTL <= r["created_at"] <= ts + EVENT_SLACK]
    if in_window:
        r = in_window[0]
        return f"wrong amount: sent {p['qty']}, policy #{r['id']} needs {r['premium']}"
    if any(r["created_at"] < ts - PENDING_TTL for r in same):
        return "registration expired (payment more than 24 hours after registering)"
    if any(r["created_at"] > ts + EVENT_SLACK for r in same):
        return "payment sent before the policy was registered"
    if pend:
        return f"message {p['message']} does not match pending {pend[0]['policy_type']} policy #{pend[0]['id']}"
    paid = conn.execute(f"SELECT * FROM policies WHERE policy_type = ? AND paid_at IS NOT NULL AND {who} "
                        "ORDER BY id DESC LIMIT 1", (ptype, arg)).fetchone()
    if paid:
        return f"no pending policy (policy #{paid['id']} was already paid): possible duplicate payment"
    return "no registered policy for this player"


def process_events(conn, events, now):
    """Match received-Xanax events to pending policies; record the rest as unmatched payments.
    Returns list of activated policy ids."""
    activated = []
    done = {r[0] for r in conn.execute("SELECT event_id FROM processed_events")}
    done |= {r[0] for r in conn.execute("SELECT event_id FROM unmatched_payments")}
    since = int(get_setting(conn, "unmatched_since", "0") or 0)
    for eid, ev in sorted(events.items(), key=lambda kv: int((kv[1] or {}).get("timestamp") or 0)):
        eid = str(eid)
        if eid in done or not isinstance(ev, dict):
            continue
        raw = str(ev.get("event", ""))
        p = parse_receive_event(raw)
        ts = int(ev.get("timestamp") or 0)
        if not p:
            continue
        is_xanax = p["item"].lower() == "xanax"
        ptype = MESSAGE_TO_TYPE.get(p["message"]) if p["message"] else None
        if not is_xanax and not ptype:
            continue  # unrelated item gift
        matchable = is_xanax and p["qty"] and ptype
        if matchable:
            who, arg = _sender_clause(p)
            row = conn.execute(
                f"""SELECT * FROM policies WHERE status IN ('pending', 'unpaid') AND policy_type = ? AND premium = ?
                    AND created_at <= ? AND created_at >= ? AND {who} ORDER BY id LIMIT 1""",
                (ptype, p["qty"], ts + EVENT_SLACK, ts - PENDING_TTL, arg)).fetchone()
            if row is not None:
                ok, _ = activate(conn, row, ts, now)
                conn.execute("INSERT INTO processed_events (event_id, policy_id, event_time, event_text, processed_at) "
                             "VALUES (?, ?, ?, ?, ?)", (eid, row["id"], ts, raw[:1000], now))
                done.add(eid)
                if ok:
                    activated.append(row["id"])
                    log.info("Payment matched: policy %s activated (event %s)", row["id"], eid)
                continue
            if ts > now - EVENT_SLACK:
                continue  # the player may still register in the next few minutes
        if ts < since:
            continue
        reason = explain_unmatched(conn, p, ptype, ts)
        conn.execute("""INSERT OR IGNORE INTO unmatched_payments (event_id, sender_id, sender_name, item, qty, message,
                                event_time, raw_text, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (eid, p["sender_id"], p["sender_name"], p["item"], p["qty"], p["message"], ts, raw[:2000],
                      reason, now))
        done.add(eid)
        log.info("Unmatched payment recorded (event %s): %s", eid, reason)
    return activated


# ----------------------------------------------------------------------------- overdose detection
# Torn's personalstats expose a single total overdose counter (v1 `overdosed`, v2 `drugs.overdoses`),
# not a per-drug overdose count. Per-drug fields are *taken* counters (xantaken / drugs.xanax, etc.).
# A claim is confirmed only when the total OD count has risen by more than the number of non-rejected
# claims already on the policy AND the taken counter for that claim's drug has risen since purchase.
def _policy_label(p):
    return f"{p['policy_type']} #{p['id']}"


def _counters_from(obj):
    """Normalise a stats dict or a policy_snapshots / od_trackers row to a counters dict."""
    if obj is None:
        return None
    get = obj.get if isinstance(obj, dict) else obj.__getitem__
    out = {}
    for k in ("overdoses",) + DRUGS + ("total",):
        try:
            v = get(k)
            out[k] = int(v) if v is not None else None
        except (KeyError, TypeError, ValueError, IndexError):
            out[k] = None
    for extra in ("snapped_at", "checked_at", "source"):
        try:
            out[extra] = get(extra)
        except (KeyError, IndexError, TypeError):
            pass
    return out


def save_policy_snapshot(conn, policy_id, stats, now, source):
    """Write the immutable purchase baseline. An 'activation' snapshot is never overwritten;
    a later activation snapshot may replace a registration/poll fallback."""
    existing = conn.execute("SELECT source FROM policy_snapshots WHERE policy_id = ?", (policy_id,)).fetchone()
    if existing and existing["source"] == "activation":
        return False
    pol = conn.execute("SELECT policy_type FROM policies WHERE id = ?", (policy_id,)).fetchone()
    if pol is None or not stats:
        return False
    c = _counters_from(stats)
    covered = json.dumps(sorted(POLICY_DRUGS.get(pol["policy_type"], ())))
    conn.execute("""INSERT OR REPLACE INTO policy_snapshots
                    (policy_id, overdoses, xanax, ecstasy, lsd, vicodin, total, snapped_at, source, covered_drugs)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (policy_id, c["overdoses"] or 0, c["xanax"], c["ecstasy"], c["lsd"], c["vicodin"], c["total"],
                  now, source, covered))
    return True


def _seed_missing_snapshots(conn, player_id, prev, current, now):
    """For active policies that still have no baseline, record one (prev counters if we have them)."""
    rows = conn.execute("""SELECT id FROM policies WHERE player_id = ? AND status = 'active'
                           AND paid_at IS NOT NULL AND id NOT IN (SELECT policy_id FROM policy_snapshots)""",
                        (player_id,)).fetchall()
    src_stats, source = (prev, "poll-prev") if prev is not None else (current, "poll")
    if src_stats is None:
        return
    for r in rows:
        save_policy_snapshot(conn, r["id"], src_stats, (prev["checked_at"] if prev and "checked_at" in prev.keys() else now)
                             if prev is not None else now, source)


def read_fresh_stats(player_id, now, stats=None):
    """Return (stats, error). Reuse a fetch from the last minute; otherwise call Torn with the owner key."""
    if stats:
        return _counters_from(stats), None
    conn = db()
    try:
        tr = conn.execute("SELECT * FROM od_trackers WHERE player_id = ?", (player_id,)).fetchone()
    finally:
        conn.close()
    if tr and now - tr["checked_at"] <= STATS_FRESH_SECONDS:
        c = _counters_from(tr)
        c["checked_at"] = tr["checked_at"]
        c["source"] = tr["source"] or "cache"
        return c, None
    key = load_owner_key()
    if not key:
        return None, "could not verify"
    try:
        fetched = fetch_drug_stats(player_id, key, budget_timeout=10)
        c = _counters_from(fetched)
        c["checked_at"] = now
        c["source"] = fetched.get("source")
        return c, None
    except TornError:
        return None, "could not verify"


def prior_claim_count(conn, policy_id, exclude_id=None):
    return conn.execute("""SELECT COUNT(*) FROM claims WHERE policy_id = ? AND status != 'rejected' AND id != ?""",
                        (policy_id, exclude_id or -1)).fetchone()[0]


def verify_claim_counters(conn, policy, drug, now, stats=None, exclude_claim_id=None, fetch_error=None):
    """Compare current public counters to the policy's purchase baseline.

    Confirmed only if (current overdoses - baseline overdoses) > non-rejected claims already on the
    policy, AND the taken counter for `drug` has risen since the baseline. Torn has no per-drug
    overdose counter, so both signals together stand in for a per-drug overdose.

    Returns (verdict, info) where verdict is 'confirmed', 'unconfirmed', or 'could_not_verify'.
    """
    snap = conn.execute("SELECT * FROM policy_snapshots WHERE policy_id = ?", (policy["id"],)).fetchone()
    baseline = _counters_from(snap)
    if baseline:
        baseline["snapped_at"] = snap["snapped_at"]
        baseline["source"] = snap["source"]
        baseline["covered_drugs"] = json.loads(snap["covered_drugs"] or "[]")
    current, err = (stats, fetch_error)
    if current is not None and not isinstance(current, dict):
        current = _counters_from(current)
    if current is None and not err:
        current, err = read_fresh_stats(policy["player_id"], now, None)
    elif current is not None:
        current = _counters_from(current)
    prior = prior_claim_count(conn, policy["id"], exclude_claim_id)
    covered = sorted(POLICY_DRUGS.get(policy["policy_type"], ()))
    info = {"verdict": None, "reason": None, "baseline": baseline, "current": current,
            "od_delta": None, "drug_delta": None, "prior_claims": prior, "drug": drug,
            "covered_drugs": covered}
    if err or current is None:
        info["verdict"] = "could_not_verify"
        info["reason"] = "could not verify"
        return info["verdict"], info
    if baseline is None or baseline.get("overdoses") is None:
        info["verdict"] = "could_not_verify"
        info["reason"] = "could not verify (no purchase snapshot)"
        return info["verdict"], info
    od_delta = current["overdoses"] - baseline["overdoses"]
    info["od_delta"] = od_delta
    if drug:
        b_d, c_d = baseline.get(drug), current.get(drug)
        if b_d is None or c_d is None:
            info["verdict"] = "could_not_verify"
            info["reason"] = f"could not verify (no {DRUG_DISPLAY.get(drug, drug)} taken counter)"
            return info["verdict"], info
        info["drug_delta"] = c_d - b_d
    if od_delta <= prior:
        info["verdict"] = "unconfirmed"
        info["reason"] = (f"no new overdose since purchase (overdoses {baseline['overdoses']}→{current['overdoses']}, "
                          f"{prior} claim(s) already filed)")
        return info["verdict"], info
    if not drug:
        info["verdict"] = "unconfirmed"
        info["reason"] = "drug unclear; cannot confirm a per-drug taken increase"
        return info["verdict"], info
    if info["drug_delta"] <= 0:
        info["verdict"] = "unconfirmed"
        name = DRUG_DISPLAY.get(drug, drug)
        info["reason"] = (f"overdose count rose, but the {name} taken counter did not rise since purchase "
                          f"({name} {baseline.get(drug)}→{current.get(drug)})")
        return info["verdict"], info
    if drug not in covered:
        info["verdict"] = "unconfirmed"
        info["reason"] = f"this policy does not cover {DRUG_DISPLAY.get(drug, drug)}"
        return info["verdict"], info
    info["verdict"] = "confirmed"
    name = DRUG_DISPLAY.get(drug, drug)
    info["reason"] = (f"confirmed: overdoses {baseline['overdoses']}→{current['overdoses']} "
                      f"(delta {od_delta}, {prior} prior claim(s)); {name} taken "
                      f"{baseline.get(drug)}→{current.get(drug)}")
    return info["verdict"], info


def format_verification(info):
    if not info:
        return ""
    verdict = info.get("verdict") or ""
    label = {"confirmed": "Confirmed", "unconfirmed": "Needs review", "could_not_verify": "Could not verify"}.get(verdict, verdict)
    reason = info.get("reason") or ""
    return f"{label}: {reason}" if reason else label


def _apply_verification(status, note, verdict, info):
    """Never auto-pay. Unconfirmed / unverifiable claims are sent to review; confirmed may stay 'pending'."""
    extra = info.get("reason") if info else None
    if verdict != "confirmed" and status == "pending":
        status = "needs_review"
    if extra and extra not in (note or ""):
        note = f"{note} {extra}".strip() if note else extra
    return status, note


def snapshot_after_activation(policy_ids):
    """Fetch current counters and store an official activation baseline for each newly activated policy."""
    ids = [int(x) for x in (policy_ids or []) if x]
    if not ids:
        return
    conn = db()
    try:
        rows = conn.execute(f"SELECT id, player_id FROM policies WHERE status = 'active' AND id IN ({','.join('?' * len(ids))})",
                            ids).fetchall()
    finally:
        conn.close()
    by_player = {}
    for r in rows:
        by_player.setdefault(r["player_id"], []).append(r["id"])
    now = int(time.time())
    for player_id, pols in by_player.items():
        stats, err = read_fresh_stats(player_id, now)
        if stats is None:
            log.warning("Activation snapshot for player %s failed: %s", player_id, err)
            continue
        prefetch_player_faction(player_id, now)
        with _od_lock:
            conn = db()
            try:
                with conn:
                    for pol_id in pols:
                        save_policy_snapshot(conn, pol_id, stats, now, "activation")
                    od_check_player(conn, player_id, stats, now)
            finally:
                conn.close()


def _file_claim(conn, policy, status, drug, od_count, t0, t1, now, note, stats=None):
    """Create (or link to an existing manual) claim for one detected overdose. Returns claim id.
    Runs the purchase-baseline counter check; never marks a claim paid."""
    payout, breakdown = calc_payout(conn, policy, drug or next(iter(sorted(POLICY_DRUGS[policy["policy_type"]]))), now)
    manual = conn.execute(
        """SELECT * FROM claims WHERE policy_id = ? AND source = 'manual' AND od_count IS NULL
           AND status IN ('needs_review', 'pending') ORDER BY id LIMIT 1""", (policy["id"],)).fetchone()
    text = f"Automatic: overdose #{od_count} detected between {t0} and {t1} (unix time)"
    exclude = manual["id"] if manual else None
    verdict, info = verify_claim_counters(conn, policy, drug, now, stats=stats, exclude_claim_id=exclude)
    status, note = _apply_verification(status, note, verdict, info)
    fac, ferr = read_player_faction(policy["player_id"], now)
    status, note, breakdown = apply_odx_check(status, note, breakdown, policy, faction=fac, fetch_error=ferr)
    vjson = json.dumps(info)
    if manual:  # the player already filed this overdose by hand: verify that claim instead of adding one
        conn.execute("""UPDATE claims SET source = 'manual+auto', status = ?, drug = ?, od_count = ?, window_start = ?,
                               od_time = ?, payout = ?, payout_json = ?, note = ?, manual_ack = 1,
                               verify_verdict = ?, verify_json = ? WHERE id = ?""",
                     (status, drug, od_count, t0, t1, payout, json.dumps(breakdown), note, verdict, vjson, manual["id"]))
        return manual["id"]
    cur = conn.execute(
        """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, drug, od_count,
                               window_start, od_time, payout, payout_json, note, verify_verdict, verify_json)
           VALUES (?, ?, ?, ?, ?, 'auto', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (policy["id"], policy["player_id"], text, status, now, drug, od_count, t0, t1, payout,
         json.dumps(breakdown), note, verdict, vjson))
    conn.execute("UPDATE policies SET claims_used = claims_used + 1 WHERE id = ?", (policy["id"],))
    return cur.lastrowid


def classify_overdose(conn, player_id, od_count, drug, candidates, t0, t1, now, stats=None):
    """Decide what one overdose (counter value od_count, happened in (t0, t1]) means.
    Returns (outcome, claim_id, policy_id, note)."""
    pols = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND status = 'active' AND paid_at IS NOT NULL
                           AND end_time > 0 AND paid_at < ? AND end_time > ? ORDER BY end_time, id""",
                        (player_id, t1, t0)).fetchall()
    if not pols:
        return "not_covered", None, None, "No policy was active at that time."
    full = [p for p in pols if p["paid_at"] <= t0 and p["end_time"] >= t1]
    partial = [p for p in pols if p not in full]
    has_slot = lambda p: p["claims_used"] < p["max_claims"]
    covers = lambda p, d: d in POLICY_DRUGS[p["policy_type"]]
    if not full and t0 < min(p["created_at"] for p in partial) - EVENT_SLACK:
        return ("unverified", None, partial[0]["id"],
                "No stats snapshot between registration and the start of coverage; the overdose may be older. "
                "The player can file manually.")
    if drug:
        match = [p for p in full if covers(p, drug) and has_slot(p)]
        if match:
            p = match[0]
            cid = _file_claim(conn, p, "pending", drug, od_count, t0, t1, now, f"Overdose on {drug} during coverage.", stats=stats)
            return "claim_filed", cid, p["id"], f"Covered by {_policy_label(p)}."
        match = [p for p in partial if covers(p, drug) and has_slot(p)]
        if match:
            p = match[0]
            edge = "started" if p["paid_at"] > t0 else "ended"
            note = (f"Overdose on {drug} between {t0} and {t1}; coverage {edge} inside that window, "
                    "so it may not be covered.")
            cid = _file_claim(conn, p, "needs_review", drug, od_count, t0, t1, now, note, stats=stats)
            return "needs_review", cid, p["id"], note
        if any(covers(p, drug) for p in pols):
            return "max_claims", None, pols[0]["id"], f"Overdose on {drug}, but the policy has no claims left."
        anyp = [p for p in full + partial if has_slot(p)]
        if anyp:
            p = anyp[0]
            note = f"Overdose on {drug}, which {_policy_label(p)} does not cover."
            cid = _file_claim(conn, p, "needs_review", drug if drug in DRUGS else "other", od_count, t0, t1, now, note, stats=stats)
            return "needs_review", cid, p["id"], note
        return "max_claims", None, pols[0]["id"], "Overdose detected, but no claims are left."
    anyp = [p for p in full if has_slot(p)] + [p for p in partial if has_slot(p)]
    anyp.sort(key=lambda p: (not any(covers(p, d) for d in candidates), p not in full))
    if not anyp:
        return "max_claims", None, pols[0]["id"], "Overdose detected, but no claims are left."
    p = anyp[0]
    what = ", ".join(candidates) if candidates else "no drug counter rose"
    note = f"Drug unclear ({what}) for overdose between {t0} and {t1}."
    if p not in full:
        note += " Coverage started or ended inside that window."
    cid = _file_claim(conn, p, "needs_review", None, od_count, t0, t1, now, note, stats=stats)
    return "needs_review", cid, p["id"], note


def od_check_player(conn, player_id, stats, now):
    """Compare fresh counters with the last snapshot; file claims for new overdoses. Call inside a transaction.
    Returns a list of (od_count, outcome, claim_id)."""
    prev = conn.execute("SELECT * FROM od_trackers WHERE player_id = ?", (player_id,)).fetchone()
    _seed_missing_snapshots(conn, player_id, prev, stats, now)
    conn.execute("""INSERT OR REPLACE INTO od_trackers (player_id, overdoses, xanax, ecstasy, lsd, vicodin, total,
                                                        checked_at, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (player_id, stats["overdoses"], stats.get("xanax"), stats.get("ecstasy"), stats.get("lsd"),
                  stats.get("vicodin"), stats.get("total"), now, stats.get("source")))
    if prev is None:
        return []  # first snapshot = baseline
    rises = stats["overdoses"] - prev["overdoses"]
    if rises <= 0:
        if rises < 0:
            log.warning("Overdose counter for %s went down (%s -> %s); new baseline", player_id,
                        prev["overdoses"], stats["overdoses"])
        return []
    deltas = {d: (stats.get(d) - prev[d]) if stats.get(d) is not None and prev[d] is not None else 0 for d in DRUGS}
    candidates = [d for d in DRUGS if deltas[d] > 0]
    if stats.get("total") is not None and prev["total"] is not None:
        if (stats["total"] - prev["total"]) - sum(max(0, v) for v in deltas.values()) > 0:
            candidates.append("other")
    drug = candidates[0] if len(candidates) == 1 else None
    t0, t1 = prev["checked_at"], now
    results = []
    for k in range(rises):
        od_count = prev["overdoses"] + k + 1
        cur = conn.execute("""INSERT OR IGNORE INTO overdoses (player_id, od_count, window_start, window_end, drug,
                                     detected_at) VALUES (?, ?, ?, ?, ?, ?)""",
                           (player_id, od_count, t0, t1, drug, now))
        if cur.rowcount == 0:
            continue  # already handled: never file the same overdose twice
        outcome, cid, pol, note = classify_overdose(conn, player_id, od_count, drug, candidates, t0, t1, now, stats=stats)
        conn.execute("UPDATE overdoses SET outcome = ?, claim_id = ?, policy_id = ?, note = ? WHERE id = ?",
                     (outcome, cid, pol, note, cur.lastrowid))
        log.info("Overdose detected: player %s #%s drug=%s -> %s (claim %s)", player_id, od_count, drug, outcome, cid)
        results.append((od_count, outcome, cid))
    return results


def players_due(conn, now, limit):
    """Players whose overdose counters should be read now, most urgent first."""
    rows = conn.execute(
        """SELECT p.player_id, p.paid_at, p.end_time, t.checked_at FROM policies p
           LEFT JOIN od_trackers t ON t.player_id = p.player_id
           WHERE p.status = 'active' AND p.paid_at IS NOT NULL AND p.end_time > 0
             AND p.claims_used < p.max_claims AND p.end_time > COALESCE(t.checked_at, 0)""").fetchall()
    best = {}
    for r in rows:
        last = r["checked_at"]
        if last is None or r["paid_at"] > last:
            prio = 0                                   # new coverage: snapshot right away
        elif r["end_time"] <= now:
            prio = 1                                   # coverage ended since the last check: final check
        elif r["end_time"] - now <= OD_PRE_END_WINDOW and now - last >= 45:
            prio = 2                                   # last check just before the end
        elif now - last >= OD_POLL_INTERVAL - 5:
            prio = 3                                   # regular 5-minute check
        else:
            continue
        key = (prio, last or 0)
        if r["player_id"] not in best or key < best[r["player_id"]]:
            best[r["player_id"]] = key
    return [pid for pid, _ in sorted(best.items(), key=lambda kv: kv[1])][:limit]


def snapshot_player(player_id, key=None, budget_timeout=0.0, purchase_policy_id=None, purchase_source=None):
    """Read one player's counters now and process any change. Best effort; returns results or None."""
    key = key or load_owner_key()
    if not key:
        return None
    try:
        stats = fetch_drug_stats(player_id, key, budget_timeout=budget_timeout)
    except TornError as e:
        log.warning("Overdose check for player %s failed: %s", player_id, e)
        return None
    prefetch_player_faction(player_id)
    with _od_lock:
        conn = db()
        try:
            with conn:
                now = int(time.time())
                if purchase_policy_id:
                    save_policy_snapshot(conn, purchase_policy_id, stats, now, purchase_source or "registration")
                return od_check_player(conn, player_id, stats, now)
        finally:
            conn.close()


def poll_overdoses(max_calls=OD_MAX_CALLS_PER_CYCLE):
    """One overdose-detection pass over due policyholders (rate limited). Returns list of results."""
    global _last_od_poll
    key = load_owner_key()
    if not key or not _od_pass_lock.acquire(blocking=False):
        return []
    try:
        _last_od_poll = time.time()
        conn = db()
        try:
            due = players_due(conn, int(time.time()), max_calls)
        finally:
            conn.close()
        results = []
        for pid in due:
            r = snapshot_player(pid, key, budget_timeout=20)
            if r is None and OWNER_LIMITER.used() >= OWNER_BUDGET_PER_MIN:
                break
            results += [(pid,) + x for x in (r or [])]
        return results
    finally:
        _od_pass_lock.release()


def poll_once(blocking=True, overdoses=True):
    """Check OompaX's events for payments, lapse unpaid policies, then (optionally) check overdoses."""
    global _last_poll
    if not _poll_lock.acquire(blocking=blocking):
        return []
    try:
        _last_poll = time.time()
        now = int(_last_poll)
        conn = db()
        activated = []
        try:
            key = load_owner_key()
            if key:
                try:
                    events = fetch_owner_events(key)
                    with conn:
                        activated = process_events(conn, events, now)
                except TornError as e:
                    log.warning("Payment check failed: %s", e)
            with conn:
                expire_unpaid(conn, now)
        finally:
            conn.close()
    finally:
        _poll_lock.release()
    if activated:
        try:
            snapshot_after_activation(activated)
        except Exception:
            log.exception("Activation snapshot failed")
    if overdoses:
        try:
            poll_overdoses()  # newly activated policies get their baseline snapshot right away
        except Exception:
            log.exception("Overdose check error")
    return activated


def poller_loop():
    while True:
        try:
            poll_once()
        except Exception:  # keep the thread alive
            log.exception("Payment poller error")
        time.sleep(POLL_INTERVAL)


def start_background():
    """Start the payment/overdose poller exactly once per deployment.
    Guarded in-process (flag) and across processes (exclusive file lock next to the database)."""
    global _bg_started, _bg_lock_file
    with _bg_lock:
        if _bg_started:
            return False
        lock_path = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), ".od_poller.lock")
        try:
            import fcntl
            f = open(lock_path, "a+")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                log.warning("Another process already runs the poller; not starting a second one.")
                return False
            _bg_lock_file = f
        except ImportError:  # non-POSIX: in-process guard only
            pass
        if not load_owner_key():
            log.warning("No owner key (TORN_OWNER_KEY or owner_key.txt): payments and overdoses won't be "
                        "auto-detected; use 'python app.py confirm <policy_id>'.")
        threading.Thread(target=poller_loop, daemon=True, name="od-poller").start()
        _bg_started = True
        log.info("Background poller started (pid %s)", os.getpid())
        return True


# ----------------------------------------------------------------------------- owner actions (HTTP + CLI)
def _profile(pid):
    return f"https://www.torn.com/profiles.php?XID={pid}"


def claim_dict(r):
    bd = json.loads(r["payout_json"]) if r["payout_json"] else None
    out = {
        "id": r["id"], "status": r["status"], "status_label": CLAIM_STATUS_LABELS.get(r["status"], r["status"]),
        "source": r["source"], "player_id": r["player_id"], "player_name": r["player_name"],
        "profile_url": _profile(r["player_id"]), "policy_id": r["policy_id"], "policy_type": r["policy_type"],
        "premium": r["premium"], "has_overdose_x": bool(r["has_overdose_x"]), "drug": r["drug"],
        "od_count": r["od_count"], "od_window_start": r["window_start"], "od_time": r["od_time"] or r["created_at"],
        "payout": r["payout"], "payout_breakdown": bd,
        "odx_summary": format_odx_summary(bd) if bd else "",
        "note": r["note"], "reason": r["reason"], "created_at": r["created_at"], "paid_at": r["paid_at"],
        "event_text": (r["event_text"] or "")[:500], "manual_text": (r["manual_text"] or "")[:500] or None,
        "verify_verdict": r["verify_verdict"] if "verify_verdict" in r.keys() else None,
        "verify": json.loads(r["verify_json"]) if "verify_json" in r.keys() and r["verify_json"] else None,
        "verification": format_verification(json.loads(r["verify_json"])) if "verify_json" in r.keys() and r["verify_json"] else "",
    }
    if r["status"] in ("pending", "needs_review") and r["payout"] is not None:
        out.update(send_xanax_info(r["player_id"], r["player_name"], r["payout"]))
    return out


_CLAIM_SELECT = """SELECT c.*, p.player_name, p.policy_type, p.premium, p.has_overdose_x
                   FROM claims c JOIN policies p ON p.id = c.policy_id"""


def list_claims(conn, which="open", limit=200):
    where = "c.status IN ('pending', 'needs_review')" if which == "open" else "1=1"
    rows = conn.execute(f"{_CLAIM_SELECT} WHERE {where} ORDER BY CASE c.status WHEN 'needs_review' THEN 0 "
                        f"WHEN 'pending' THEN 1 ELSE 2 END, c.id DESC LIMIT ?", (limit,)).fetchall()
    return [claim_dict(r) for r in rows]


def list_unmatched(conn, which="open", limit=200):
    where = "status = 'open'" if which == "open" else "1=1"
    rows = conn.execute(f"SELECT * FROM unmatched_payments WHERE {where} ORDER BY event_time DESC LIMIT ?",
                        (limit,)).fetchall()
    return [{**dict(r), "profile_url": _profile(r["sender_id"]) if r["sender_id"] else None} for r in rows]


def list_refunds(conn):
    rows = conn.execute("""SELECT * FROM policies WHERE status = 'rejected' AND refund_status IS NULL
                           ORDER BY id DESC""").fetchall()
    return [{"policy_id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
             "profile_url": _profile(r["player_id"]), "policy_type": r["policy_type"], "premium": r["premium"],
             "message": r["message"], "paid_at": r["paid_at"], "reason": r["note"]} for r in rows]


def list_overdoses(conn, limit=50):
    rows = conn.execute("""SELECT o.*, (SELECT player_name FROM policies p WHERE p.player_id = o.player_id
                                        ORDER BY id DESC LIMIT 1) AS player_name
                           FROM overdoses o ORDER BY o.id DESC LIMIT ?""", (limit,)).fetchall()
    return [{**dict(r), "profile_url": _profile(r["player_id"])} for r in rows]


def list_pending_payments(conn, now):
    rows = conn.execute("SELECT * FROM policies WHERE status = 'pending' AND created_at > ? ORDER BY id DESC",
                        (now - PENDING_TTL,)).fetchall()
    return [{"policy_id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
             "profile_url": _profile(r["player_id"]), "policy_type": r["policy_type"], "premium": r["premium"],
             "message": r["message"], "created_at": r["created_at"],
             "expires_at": r["created_at"] + PENDING_TTL} for r in rows]


def summary(conn, now):
    one = lambda sql, *a: conn.execute(sql, a).fetchone()
    pend = one("SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies WHERE status = 'pending' AND created_at > ?",
               now - PENDING_TTL)
    active = one("""SELECT COUNT(*) FROM policies WHERE status = 'active' AND end_time > ?
                    AND claims_used < max_claims""", now)[0]
    to_pay = one("SELECT COUNT(*), COALESCE(SUM(payout), 0) FROM claims WHERE status = 'pending'")
    review = one("SELECT COUNT(*) FROM claims WHERE status = 'needs_review'")[0]
    refunds = one("SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies WHERE status = 'rejected' "
                  "AND refund_status IS NULL")
    unm = one("SELECT COUNT(*), COALESCE(SUM(qty), 0) FROM unmatched_payments WHERE status = 'open'")
    recv_pol = one("SELECT COALESCE(SUM(premium), 0) FROM policies WHERE paid_at IS NOT NULL AND test_mode = 0")[0]
    recv_unm = one("SELECT COALESCE(SUM(qty), 0) FROM unmatched_payments WHERE item = 'Xanax' OR LOWER(item) = 'xanax'")[0]
    paid_out = one("SELECT COALESCE(SUM(payout), 0) FROM claims WHERE status = 'paid'")[0]
    refunded = one("SELECT COALESCE(SUM(premium), 0) FROM policies WHERE refund_status = 'refunded'")[0] + \
        one("SELECT COALESCE(SUM(qty), 0) FROM unmatched_payments WHERE status = 'refunded'")[0]
    return {
        "pending_payments": pend[0], "pending_payments_xanax": pend[1], "active_policies": active,
        "claims_to_pay": to_pay[0], "claims_to_pay_xanax": to_pay[1], "claims_needing_review": review,
        "refunds_owed": refunds[0], "refunds_owed_xanax": refunds[1],
        "unmatched_open": unm[0], "unmatched_open_xanax": unm[1],
        "xanax_owed": to_pay[1] + refunds[1],
        "xanax_received": recv_pol + recv_unm, "xanax_paid_out": paid_out, "xanax_refunded": refunded,
        "owner_key_configured": bool(load_owner_key()),
        "last_payment_check": int(_last_poll) or None, "last_overdose_check": int(_last_od_poll) or None,
    }


def dashboard(conn, now):
    return {"summary": summary(conn, now), "claims": list_claims(conn, "open"),
            "recent_claims": [c for c in list_claims(conn, "all", 30) if c["status"] in ("paid", "rejected")],
            "unmatched": list_unmatched(conn, "open"), "refunds": list_refunds(conn),
            "pending_payments": list_pending_payments(conn, now), "overdoses": list_overdoses(conn, 30),
            "generated_at": now}


# ----------------------------------------------------------------------------- owner search, reports, CSV export
# `which` is a legacy list param (open/all) and does not by itself switch the endpoint
# to the paged envelope — existing clients expect a bare list for ?which=all.
FILTER_PARAM_KEYS = ("q", "search", "policy_type", "policy_status", "claim_status",
                     "from", "to", "date_from", "date_to", "date_field", "period",
                     "limit", "offset")
DATE_FIELDS = ("created", "activated", "claim")
REPORT_PERIODS = ("day", "week", "month")
PAGE_DEFAULT, PAGE_MAX = 200, 1000


class FilterError(ValueError):
    """Invalid search / date filter from the owner dashboard or CLI."""


def _filter_get(src, *keys, default=None):
    if src is None:
        return default
    get = src.get if hasattr(src, "get") else None
    if get is None:
        return default
    for k in keys:
        v = get(k)
        if v is not None and v != "":
            return v
    return default


def parse_day_bound(value, end=False):
    """Parse YYYY-MM-DD as Torn City Time (UTC). `end=True` is 23:59:59 that day."""
    if value in (None, ""):
        return None
    raw = str(value).strip()
    try:
        if raw.isdigit() and len(raw) >= 9:
            return int(raw)
        day = datetime.datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise FilterError(f"Dates must be YYYY-MM-DD (got {raw!r}).")
    ts = int(day.timestamp())
    return ts + 86399 if end else ts


def parse_admin_filters(src=None, now=None):
    """Read owner list/report filters from a Flask request, a dict, or CLI flags."""
    if src is None:
        try:
            src = request.args
        except Exception:
            src = {}
    q = str(_filter_get(src, "q", "search", default="") or "").strip()
    ptype = str(_filter_get(src, "policy_type", "type", default="") or "").strip()
    pstatus = str(_filter_get(src, "policy_status", "status", default="") or "").strip()
    cstatus = str(_filter_get(src, "claim_status", default="") or "").strip()
    date_field = str(_filter_get(src, "date_field", default="created") or "created").strip().lower()
    if date_field not in DATE_FIELDS:
        raise FilterError("date_field must be created, activated or claim.")
    period = str(_filter_get(src, "period", default="day") or "day").strip().lower()
    if period not in REPORT_PERIODS:
        raise FilterError("period must be day, week or month.")
    which = str(_filter_get(src, "which", default="") or "").strip() or None
    date_from = parse_day_bound(_filter_get(src, "from", "date_from"), end=False)
    date_to = parse_day_bound(_filter_get(src, "to", "date_to"), end=True)
    limit_raw, offset_raw = _filter_get(src, "limit"), _filter_get(src, "offset")
    limit = to_int(limit_raw) if limit_raw not in (None, "") else None
    offset = to_int(offset_raw) if offset_raw not in (None, "") else None
    if limit is not None and limit < 0:
        raise FilterError("limit must be zero or a positive whole number.")
    if offset is not None and offset < 0:
        raise FilterError("offset must be zero or a positive whole number.")
    requested = False
    keys = getattr(src, "keys", lambda: src if isinstance(src, dict) else [])()
    for k in keys:
        if str(k) in FILTER_PARAM_KEYS:
            requested = True
            break
    return {
        "q": q, "policy_type": ptype, "policy_status": pstatus, "claim_status": cstatus,
        "date_field": date_field, "date_from": date_from, "date_to": date_to, "period": period,
        "which": which, "limit": limit, "offset": offset, "requested": requested,
    }


def _page(flt):
    limit = flt.get("limit")
    if limit is None:
        limit = PAGE_DEFAULT
    limit = min(max(int(limit), 0), PAGE_MAX)
    offset = max(int(flt.get("offset") or 0), 0)
    return limit, offset


def _player_match_sql(name_expr, id_expr, q, params, name_collate=True):
    q = (q or "").strip()
    if not q:
        return "1=1"
    if name_collate:
        bits = [f"{name_expr} COLLATE NOCASE LIKE ?"]
    else:
        bits = [f"{name_expr} LIKE ?"]
    params.append(f"%{q}%")
    pid = to_int(q)
    if pid is not None:
        bits.append(f"{id_expr} = ?")
        params.append(pid)
    return "(" + " OR ".join(bits) + ")"


def _date_sql(expr, flt, params):
    if flt.get("date_from") is None and flt.get("date_to") is None:
        return "1=1"
    parts = [f"{expr} IS NOT NULL"]
    if flt.get("date_from") is not None:
        parts.append(f"{expr} >= ?")
        params.append(flt["date_from"])
    if flt.get("date_to") is not None:
        parts.append(f"{expr} <= ?")
        params.append(flt["date_to"])
    return "(" + " AND ".join(parts) + ")"


def _policy_date_expr(alias, field):
    if field == "activated":
        return f"{alias}.paid_at"
    if field == "claim":
        return (f"(SELECT COALESCE(c.od_time, c.created_at) FROM claims c "
                f"WHERE c.policy_id = {alias}.id ORDER BY COALESCE(c.od_time, c.created_at) DESC LIMIT 1)")
    return f"{alias}.created_at"


def _claim_date_expr(field):
    if field == "activated":
        return "p.paid_at"
    if field == "claim":
        return "COALESCE(c.od_time, c.created_at)"
    return "c.created_at"


def _policy_where(flt, params, alias="p", include_claim_status=True):
    clauses = ["1=1"]
    clauses.append(_player_match_sql(f"{alias}.player_name", f"{alias}.player_id", flt.get("q"), params))
    if flt.get("policy_type"):
        clauses.append(f"{alias}.policy_type = ?")
        params.append(flt["policy_type"])
    if flt.get("policy_status"):
        clauses.append(f"{alias}.status = ?")
        params.append(flt["policy_status"])
    if include_claim_status and flt.get("claim_status"):
        clauses.append(f"EXISTS (SELECT 1 FROM claims cxs WHERE cxs.policy_id = {alias}.id AND cxs.status = ?)")
        params.append(flt["claim_status"])
    clauses.append(_date_sql(_policy_date_expr(alias, flt.get("date_field") or "created"), flt, params))
    return " AND ".join(clauses)


def _claim_where(flt, params, which=None):
    clauses = ["1=1"]
    which = which if which is not None else flt.get("which")
    if which == "open" or which is None:
        if not flt.get("claim_status"):
            clauses.append("c.status IN ('pending', 'needs_review')")
    # which == "all" or a specific claim_status: no default status filter
    clauses.append(_player_match_sql("p.player_name", "c.player_id", flt.get("q"), params))
    if flt.get("policy_type"):
        clauses.append("p.policy_type = ?")
        params.append(flt["policy_type"])
    if flt.get("policy_status"):
        clauses.append("p.status = ?")
        params.append(flt["policy_status"])
    if flt.get("claim_status"):
        clauses.append("c.status = ?")
        params.append(flt["claim_status"])
    clauses.append(_date_sql(_claim_date_expr(flt.get("date_field") or "claim"), flt, params))
    return " AND ".join(clauses)


def _unmatched_where(flt, params, which=None):
    clauses = ["1=1"]
    which = which if which is not None else flt.get("which")
    if which != "all" and not flt.get("claim_status") and not flt.get("policy_status"):
        # default: open items, unless the caller asked for a specific status
        if not which or which == "open":
            clauses.append("u.status = 'open'")
    if flt.get("policy_status"):
        clauses.append("u.status = ?")
        params.append(flt["policy_status"])
    clauses.append(_player_match_sql("u.sender_name", "u.sender_id", flt.get("q"), params))
    expr = "u.created_at" if (flt.get("date_field") or "created") == "created" else "u.event_time"
    clauses.append(_date_sql(expr, flt, params))
    return " AND ".join(clauses)


def _paged_result(items, total, flt):
    limit, offset = _page(flt)
    return {"items": items, "total": total, "limit": limit, "offset": offset, "filters": {
        "q": flt.get("q") or "", "policy_type": flt.get("policy_type") or "",
        "policy_status": flt.get("policy_status") or "", "claim_status": flt.get("claim_status") or "",
        "date_field": flt.get("date_field") or "created", "date_from": flt.get("date_from"),
        "date_to": flt.get("date_to"), "period": flt.get("period") or "day",
    }}


def policy_dict(r, now=None):
    st = r["status"]
    return {
        "id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
        "profile_url": _profile(r["player_id"]), "policy_type": r["policy_type"],
        "premium": r["premium"], "message": r["message"],
        "status": st, "status_label": STATUS_LABELS.get(st, st.title() if st else st),
        "created_at": r["created_at"], "paid_at": r["paid_at"], "end_time": r["end_time"],
        "max_claims": r["max_claims"], "claims_used": r["claims_used"],
        "has_overdose_x": bool(_policy_field(r, "has_overdose_x", 0)),
        "faction_id": _policy_field(r, "faction_id"), "faction_name": _policy_field(r, "faction_name"),
        "odx_detected_at": _policy_field(r, "odx_detected_at"),
        "test_mode": bool(_policy_field(r, "test_mode", 0)),
        "note": _policy_field(r, "note"), "refund_status": _policy_field(r, "refund_status"),
        "refunded_at": _policy_field(r, "refunded_at"),
    }


def query_policies(conn, now, flt):
    params = []
    where = _policy_where(flt, params)
    total = conn.execute(f"SELECT COUNT(*) FROM policies p WHERE {where}", params).fetchone()[0]
    limit, offset = _page(flt)
    rows = conn.execute(
        f"SELECT * FROM policies p WHERE {where} ORDER BY p.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()
    return _paged_result([policy_dict(r, now) for r in rows], total, flt)


def query_claims(conn, now, flt, which=None):
    params = []
    where = _claim_where(flt, params, which=which)
    total = conn.execute(f"SELECT COUNT(*) FROM claims c JOIN policies p ON p.id = c.policy_id WHERE {where}",
                         params).fetchone()[0]
    limit, offset = _page(flt)
    rows = conn.execute(
        f"{_CLAIM_SELECT} WHERE {where} ORDER BY CASE c.status WHEN 'needs_review' THEN 0 "
        f"WHEN 'pending' THEN 1 ELSE 2 END, c.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()
    return _paged_result([claim_dict(r) for r in rows], total, flt)


def query_payments(conn, now, flt):
    """Pending and paid policy payments (premiums sent / waiting)."""
    params = []
    clauses = [_policy_where(flt, params, include_claim_status=True)]
    if not flt.get("policy_status"):
        clauses.append("p.status IN ('pending', 'active', 'expired', 'claimed', 'rejected')")
    where = " AND ".join(clauses)
    total = conn.execute(f"SELECT COUNT(*) FROM policies p WHERE {where}", params).fetchone()[0]
    limit, offset = _page(flt)
    rows = conn.execute(
        f"SELECT * FROM policies p WHERE {where} ORDER BY COALESCE(p.paid_at, p.created_at) DESC, p.id DESC "
        f"LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
    items = []
    for r in rows:
        d = policy_dict(r, now)
        d["expires_at"] = (r["created_at"] + PENDING_TTL) if r["status"] == "pending" else None
        items.append(d)
    return _paged_result(items, total, flt)


def unmatched_dict(r):
    return {**dict(r), "profile_url": _profile(r["sender_id"]) if r["sender_id"] else None}


def query_unmatched(conn, now, flt, which=None):
    params = []
    where = _unmatched_where(flt, params, which=which)
    total = conn.execute(f"SELECT COUNT(*) FROM unmatched_payments u WHERE {where}", params).fetchone()[0]
    limit, offset = _page(flt)
    rows = conn.execute(
        f"SELECT * FROM unmatched_payments u WHERE {where} ORDER BY u.event_time DESC LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()
    return _paged_result([unmatched_dict(r) for r in rows], total, flt)


def _bucket(ts, period):
    if not ts:
        return None
    day = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).date()
    if period == "month":
        return f"{day.year:04d}-{day.month:02d}"
    if period == "week":
        iso = day.isocalendar()
        return f"{iso[0]:04d}-W{iso[1]:02d}"
    return day.isoformat()


def _loyalty_tier(clean):
    bonus = next((b for need, b in LOYALTY_TIERS if clean >= need), 0)
    if bonus == 0:
        next_need = min(need for need, _ in LOYALTY_TIERS)
        return "none", bonus, next_need
    # highest matching tier label
    for need, b in LOYALTY_TIERS:
        if clean >= need:
            return f"{need}+ clean", b, None
    return "none", 0, None


def report_spec():
    """Name, title and description for every report and searchable-list export."""
    return [
        ("claims_to_pay", "Claims to pay", "Open claims waiting to be paid, with the Send Xanax line and payout breakdown."),
        ("all_claims", "All claims", "Every claim and its outcome (to pay, needs review, paid, denied)."),
        ("active_policies", "Active policies", "Policies that are currently in coverage."),
        ("policies_by_type_status", "Policies by type and status", "Counts and premium totals grouped by policy type and status."),
        ("revenue_vs_payouts", "Revenue vs payouts", "Premiums received, payouts paid, refunds, net and loss ratio by day, week or month."),
        ("unmatched_payments", "Unmatched payments", "Xanax (or other items) received that matched no policy."),
        ("refunds", "Refunds owed and paid", "Rejected paid policies awaiting a refund, and refunds already marked paid."),
        ("loyalty_summary", "Loyalty summary", "Clean policies in the 90-day window, current tier and bonus per player."),
        ("player_summary", "Per-player summary", "Policies bought, premiums paid, claims, payouts and net per player."),
        ("odx_policies", "Overdose X policies", "Policies where Overdose X was detected at purchase."),
        ("claims", "Claims list", "Searchable claims list (same filters as the dashboard)."),
        ("policies", "Policies list", "Searchable policies list."),
        ("payments", "Payments list", "Searchable policy payments (pending and received)."),
        ("unmatched", "Unmatched-payments list", "Searchable unmatched-payments list."),
    ]


REPORT_NAMES = [n for n, _, _ in report_spec()]


def _rows_from_claims(items, include_outcome=True):
    rows, cols = [], ["claim_id", "status", "status_label", "player_id", "player_name", "policy_id",
                      "policy_type", "drug", "od_time", "payout", "formula", "send_line", "send_url",
                      "odx_summary", "verification", "note", "source", "created_at", "paid_at"]
    if include_outcome:
        pass
    for c in items:
        bd = c.get("payout_breakdown") or {}
        rows.append({
            "claim_id": c["id"], "status": c["status"], "status_label": c["status_label"],
            "player_id": c["player_id"], "player_name": c["player_name"], "policy_id": c["policy_id"],
            "policy_type": c["policy_type"], "drug": c.get("drug"), "od_time": c.get("od_time"),
            "payout": c.get("payout"), "formula": bd.get("formula"),
            "send_line": c.get("send_line") or "", "send_url": c.get("send_url") or "",
            "odx_summary": c.get("odx_summary") or "", "verification": c.get("verification") or "",
            "note": c.get("note") or "", "source": c.get("source"),
            "created_at": c.get("created_at"), "paid_at": c.get("paid_at"),
        })
    return cols, rows


def build_report(conn, name, flt, now):
    """Return {name, title, columns, rows, totals, generated_at} for a report or list export."""
    specs = {n: (title, desc) for n, title, desc in report_spec()}
    if name not in specs:
        raise FilterError(f"Unknown report {name!r}. Use one of: {', '.join(REPORT_NAMES)}.")
    title, desc = specs[name]
    totals = {}
    # Widen pages for reports (still capped).
    use = dict(flt)
    if use.get("limit") is None:
        use["limit"] = PAGE_MAX

    if name in ("claims_to_pay", "all_claims", "claims"):
        which = "open" if name == "claims_to_pay" else "all"
        cf = dict(use)
        if name == "claims_to_pay":
            cf["claim_status"] = cf.get("claim_status") or "pending"
            # include needs_review too if no explicit status? The report is "claims to pay"
            # with send line. I'll include pending only by default; if they set claim_status, honor it.
            if not flt.get("claim_status"):
                # pending only for "to pay"; also show needs_review? Title says "to pay".
                cf["claim_status"] = "pending"
                cf["which"] = "all"
        else:
            cf["which"] = "all"
            if name == "claims" and flt.get("which") == "open":
                cf["which"] = "open"
        data = query_claims(conn, now, cf, which=cf["which"])
        if name == "claims_to_pay" and not flt.get("claim_status"):
            # already pending-only
            pass
        cols, rows = _rows_from_claims(data["items"])
        totals = {"count": data["total"], "payout": sum((r["payout"] or 0) for r in rows)}

    elif name in ("active_policies", "odx_policies", "policies", "payments"):
        pf = dict(use)
        if name == "active_policies":
            pf["policy_status"] = pf.get("policy_status") or "active"
        data = query_payments(conn, now, pf) if name == "payments" else query_policies(conn, now, pf)
        items = data["items"]
        if name == "odx_policies":
            items = [r for r in items if r.get("has_overdose_x")]
            # recount with a SQL filter for totals
            params = []
            where = _policy_where(pf, params) + " AND p.has_overdose_x = 1"
            total = conn.execute(f"SELECT COUNT(*) FROM policies p WHERE {where}", params).fetchone()[0]
            # re-query odx only
            limit, offset = _page(pf)
            rows_db = conn.execute(
                f"SELECT * FROM policies p WHERE {where} ORDER BY p.id DESC LIMIT ? OFFSET ?",
                params + [limit, offset]).fetchall()
            items = [policy_dict(r, now) for r in rows_db]
            data = _paged_result(items, total, pf)
        cols = ["id", "player_id", "player_name", "policy_type", "premium", "status", "status_label",
                "created_at", "paid_at", "end_time", "claims_used", "max_claims", "has_overdose_x",
                "faction_id", "faction_name", "message"]
        rows = [{k: r.get(k) for k in cols} for r in data["items"]]
        totals = {"count": data["total"], "premium": sum((r["premium"] or 0) for r in rows)}

    elif name == "policies_by_type_status":
        params = []
        where = _policy_where(use, params)
        db_rows = conn.execute(
            f"""SELECT p.policy_type, p.status, COUNT(*) AS count, COALESCE(SUM(p.premium), 0) AS premium
                FROM policies p WHERE {where}
                GROUP BY p.policy_type, p.status ORDER BY p.policy_type, p.status""", params).fetchall()
        cols = ["policy_type", "status", "status_label", "count", "premium"]
        rows = [{"policy_type": r["policy_type"], "status": r["status"],
                 "status_label": STATUS_LABELS.get(r["status"], r["status"]),
                 "count": r["count"], "premium": r["premium"]} for r in db_rows]
        totals = {"count": sum(r["count"] for r in rows), "premium": sum(r["premium"] for r in rows)}

    elif name == "revenue_vs_payouts":
        period = use.get("period") or "day"
        buckets = collections.OrderedDict()

        def acc(key, field, amount):
            if not key:
                return
            row = buckets.setdefault(key, {"period": key, "premiums": 0, "payouts": 0, "refunds": 0,
                                           "net": 0, "loss_ratio": None})
            row[field] += int(amount or 0)

        params = []
        # premiums received: paid policies (exclude test_mode), date = paid_at (activated)
        pflt = dict(use)
        if not pflt.get("date_field") or pflt.get("date_field") == "created":
            # revenue is earned at activation unless the user picked another field
            pass
        # Use paid_at for premiums unless date_field is created
        src_field = "p.created_at" if use.get("date_field") == "created" else "p.paid_at"
        pwhere = _player_match_sql("p.player_name", "p.player_id", use.get("q"), params)
        if use.get("policy_type"):
            pwhere += " AND p.policy_type = ?"
            params.append(use["policy_type"])
        if use.get("policy_status"):
            pwhere += " AND p.status = ?"
            params.append(use["policy_status"])
        pwhere += " AND p.paid_at IS NOT NULL AND p.test_mode = 0 AND " + _date_sql(src_field, use, params)
        for r in conn.execute(f"SELECT {src_field} AS ts, p.premium FROM policies p WHERE {pwhere}", params):
            acc(_bucket(r["ts"], period), "premiums", r["premium"])

        params = []
        cwhere = _claim_where({**use, "which": "all", "claim_status": use.get("claim_status") or "paid"}, params, which="all")
        for r in conn.execute(f"""SELECT c.paid_at AS ts, c.payout FROM claims c
                                  JOIN policies p ON p.id = c.policy_id WHERE {cwhere} AND c.status = 'paid'""", params):
            acc(_bucket(r["ts"], period), "payouts", r["payout"])

        params = []
        rwhere = _policy_where(use, params, include_claim_status=False)
        rwhere += " AND p.refund_status = 'refunded'"
        r_expr = "p.refunded_at"
        rwhere += " AND " + _date_sql(r_expr, use, params)
        for r in conn.execute(f"SELECT p.refunded_at AS ts, p.premium FROM policies p WHERE {rwhere}", params):
            acc(_bucket(r["ts"], period), "refunds", r["premium"])

        params = []
        uwhere = _player_match_sql("u.sender_name", "u.sender_id", use.get("q"), params)
        uwhere += " AND u.status = 'refunded' AND " + _date_sql("u.resolved_at", use, params)
        for r in conn.execute(f"SELECT u.resolved_at AS ts, u.qty FROM unmatched_payments u WHERE {uwhere}", params):
            acc(_bucket(r["ts"], period), "refunds", r["qty"])

        cols = ["period", "premiums", "payouts", "refunds", "net", "loss_ratio"]
        rows = []
        for key, row in buckets.items():
            prem, pay, ref = row["premiums"], row["payouts"], row["refunds"]
            row["net"] = prem - pay - ref
            row["loss_ratio"] = round((pay + ref) / prem, 4) if prem else None
            rows.append(row)
        rows.sort(key=lambda r: r["period"] or "")
        totals = {
            "premiums": sum(r["premiums"] for r in rows),
            "payouts": sum(r["payouts"] for r in rows),
            "refunds": sum(r["refunds"] for r in rows),
            "net": sum(r["net"] for r in rows),
        }
        totals["loss_ratio"] = round((totals["payouts"] + totals["refunds"]) / totals["premiums"], 4) if totals["premiums"] else None

    elif name in ("unmatched_payments", "unmatched"):
        uf = dict(use)
        uf["which"] = "all" if name == "unmatched_payments" or use.get("which") == "all" else (use.get("which") or "open")
        if name == "unmatched_payments":
            uf["which"] = "all"
        data = query_unmatched(conn, now, uf, which=uf["which"])
        cols = ["id", "status", "sender_id", "sender_name", "item", "qty", "message", "reason",
                "event_time", "created_at", "note"]
        rows = [{k: r.get(k) for k in cols} for r in data["items"]]
        totals = {"count": data["total"], "qty": sum((r.get("qty") or 0) for r in rows)}

    elif name == "refunds":
        params = []
        where = _policy_where(use, params, include_claim_status=False)
        where += " AND p.status = 'rejected'"
        rows_db = conn.execute(
            f"SELECT * FROM policies p WHERE {where} ORDER BY COALESCE(p.refunded_at, p.paid_at) DESC, p.id DESC",
            params).fetchall()
        cols = ["policy_id", "player_id", "player_name", "policy_type", "premium", "paid_at",
                "refund_status", "refunded_at", "reason"]
        rows = []
        owed = paid = 0
        for r in rows_db:
            st = r["refund_status"] or "owed"
            if st == "refunded":
                paid += r["premium"] or 0
            else:
                owed += r["premium"] or 0
            rows.append({
                "policy_id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
                "policy_type": r["policy_type"], "premium": r["premium"], "paid_at": r["paid_at"],
                "refund_status": st, "refunded_at": r["refunded_at"], "reason": r["note"],
            })
        # unmatched refunds already paid
        params = []
        uwhere = _player_match_sql("u.sender_name", "u.sender_id", use.get("q"), params)
        uwhere += " AND u.status = 'refunded' AND " + _date_sql("COALESCE(u.resolved_at, u.event_time)", use, params)
        for r in conn.execute(f"SELECT * FROM unmatched_payments u WHERE {uwhere}", params):
            paid += r["qty"] or 0
            rows.append({
                "policy_id": None, "player_id": r["sender_id"], "player_name": r["sender_name"],
                "policy_type": "unmatched", "premium": r["qty"], "paid_at": r["event_time"],
                "refund_status": "refunded", "refunded_at": r["resolved_at"],
                "reason": r["note"] or r["reason"],
            })
        totals = {"count": len(rows), "owed": owed, "paid": paid}

    elif name == "loyalty_summary":
        at = use.get("date_to") or now
        params = []
        where = _policy_where(use, params, include_claim_status=False)
        players = conn.execute(
            f"SELECT DISTINCT p.player_id, p.player_name FROM policies p WHERE {where} ORDER BY p.player_name COLLATE NOCASE",
            params).fetchall()
        cols = ["player_id", "player_name", "clean_policies", "tier", "bonus", "window_days"]
        rows = []
        for r in players:
            clean, bonus = loyalty_at(conn, r["player_id"], at)
            tier, bonus, _ = _loyalty_tier(clean)
            rows.append({
                "player_id": r["player_id"], "player_name": r["player_name"],
                "clean_policies": clean, "tier": tier, "bonus": bonus,
                "window_days": LOYALTY_WINDOW_DAYS,
            })
        totals = {"players": len(rows), "at": at}

    elif name == "player_summary":
        params = []
        where = _policy_where(use, params, include_claim_status=False)
        # Aggregate policies in the filter; claims/payouts for those players, optionally date-filtered.
        pol_rows = conn.execute(
            f"""SELECT p.player_id, p.player_name,
                       COUNT(*) AS policies_bought,
                       COALESCE(SUM(CASE WHEN p.paid_at IS NOT NULL AND p.test_mode = 0 THEN p.premium ELSE 0 END), 0) AS premiums_paid,
                       COALESCE(SUM(CASE WHEN p.has_overdose_x = 1 THEN 1 ELSE 0 END), 0) AS odx_policies
                FROM policies p WHERE {where}
                GROUP BY p.player_id, p.player_name ORDER BY p.player_name COLLATE NOCASE""", params).fetchall()
        cols = ["player_id", "player_name", "policies_bought", "premiums_paid", "claims", "payouts",
                "refunds", "net", "odx_policies"]
        rows = []
        for r in pol_rows:
            pid = r["player_id"]
            cparams = []
            cflt = dict(use)
            cflt["q"] = str(pid)
            cwhere = _claim_where({**cflt, "which": "all"}, cparams, which="all")
            # The q filter would also match name; use player_id equality only
            cparams = []
            extra = "c.player_id = ?"
            cparams.append(pid)
            if use.get("policy_type"):
                extra += " AND p.policy_type = ?"
                cparams.append(use["policy_type"])
            extra += " AND " + _date_sql(_claim_date_expr(use.get("date_field") or "claim"), use, cparams)
            cr = conn.execute(
                f"""SELECT COUNT(*) AS claims, COALESCE(SUM(CASE WHEN c.status = 'paid' THEN c.payout ELSE 0 END), 0) AS payouts
                    FROM claims c JOIN policies p ON p.id = c.policy_id WHERE {extra}""", cparams).fetchone()
            rparams = [pid]
            refunds = conn.execute(
                """SELECT COALESCE(SUM(premium), 0) FROM policies
                   WHERE player_id = ? AND refund_status = 'refunded'""", rparams).fetchone()[0]
            net = r["premiums_paid"] - cr["payouts"] - refunds
            rows.append({
                "player_id": pid, "player_name": r["player_name"],
                "policies_bought": r["policies_bought"], "premiums_paid": r["premiums_paid"],
                "claims": cr["claims"], "payouts": cr["payouts"], "refunds": refunds, "net": net,
                "odx_policies": r["odx_policies"],
            })
        totals = {
            "players": len(rows),
            "premiums_paid": sum(r["premiums_paid"] for r in rows),
            "payouts": sum(r["payouts"] for r in rows),
            "refunds": sum(r["refunds"] for r in rows),
            "net": sum(r["net"] for r in rows),
        }
    else:
        raise FilterError(f"Unknown report {name!r}.")

    return {
        "name": name, "title": title, "description": desc,
        "columns": cols, "rows": rows, "totals": totals,
        "generated_at": now, "count": len(rows),
    }


def csv_safe(value):
    """Guard against spreadsheet formula injection. Prefix = + - @ (and tab/CR) with a single quote."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    s = str(value)
    if s and s[0] in "=+-@\t\r":
        return "'" + s
    return s


def report_to_csv(report):
    """UTF-8 CSV (with BOM for Excel) for a build_report() result."""
    buf = io.StringIO()
    cols = list(report["columns"])
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(cols)
    for row in report["rows"]:
        writer.writerow([csv_safe(row.get(c)) for c in cols])
    if report.get("totals"):
        # a blank line then a totals row, keys that match columns first
        writer.writerow([])
        tot = report["totals"]
        line = []
        used = False
        for i, c in enumerate(cols):
            if c in tot:
                line.append(csv_safe(tot[c]))
                used = True
            elif i == 0:
                line.append("TOTAL")
            else:
                line.append("")
        if used:
            writer.writerow(line)
        else:
            writer.writerow(["TOTAL"] + [f"{k}={csv_safe(v)}" for k, v in tot.items()])
    text = buf.getvalue()
    return "\ufeff" + text  # UTF-8 BOM


def csv_filename(name, now=None):
    day = datetime.datetime.fromtimestamp(now or time.time(), tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    safe = re.sub(r"[^a-z0-9_]+", "-", name.lower()).strip("-") or "report"
    return f"od-insurance-{safe}-{day}.csv"


def parse_report_argv(argv):
    """Parse `report <name> [--from D] [--to D] [--csv file] ...` into (name, filters, csv_path)."""
    if not argv:
        raise FilterError("Usage: python app.py report <name> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--csv file]")
    name, rest = argv[0], list(argv[1:])
    src, csv_path = {}, None
    while rest:
        tok = rest.pop(0)
        if tok in ("--from", "--to", "--csv", "--q", "--type", "--status", "--claim-status",
                   "--date-field", "--period", "--which", "--limit", "--offset"):
            if not rest:
                raise FilterError(f"{tok} needs a value.")
            val = rest.pop(0)
            key = {"--from": "from", "--to": "to", "--csv": None, "--q": "q", "--type": "policy_type",
                   "--status": "policy_status", "--claim-status": "claim_status",
                   "--date-field": "date_field", "--period": "period", "--which": "which",
                   "--limit": "limit", "--offset": "offset"}[tok]
            if tok == "--csv":
                csv_path = val
            else:
                src[key] = val
        elif tok.startswith("--") and "=" in tok:
            k, val = tok.split("=", 1)
            rest = [k, val] + rest
        else:
            raise FilterError(f"Unknown argument {tok!r}.")
    return name, parse_admin_filters(src), csv_path


def format_report_text(report):
    cols = report["columns"]
    lines = [f"{report['title']} ({report['name']})  {report.get('count', len(report['rows']))} row(s)"]
    if report.get("description"):
        lines.append(report["description"])
    lines.append("\t".join(cols))
    for row in report["rows"]:
        lines.append("\t".join("" if row.get(c) is None else str(row.get(c)) for c in cols))
    if report.get("totals"):
        lines.append("totals: " + ", ".join(f"{k}={v}" for k, v in report["totals"].items()))
    return "\n".join(lines) + "\n"


def action_pay_claim(conn, claim_id, now):
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] != "pending":
        return False, f"Claim #{claim_id} is '{r['status']}'; only claims to pay can be marked paid."
    conn.execute("UPDATE claims SET status = 'paid', paid_at = ? WHERE id = ?", (now, claim_id))
    name = conn.execute("SELECT player_name FROM policies WHERE id = ?", (r["policy_id"],)).fetchone()
    info = send_xanax_info(r["player_id"], name["player_name"] if name else None, r["payout"])
    return True, f"Claim #{claim_id} marked paid ({r['payout']} Xanax). {info['send_line']}\n{info['send_url']}"


def action_reject_claim(conn, claim_id, reason, now):
    reason = str(reason or "").strip()[:300]
    if not reason:
        return False, "A reason is required."
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] not in ("pending", "needs_review"):
        return False, f"Claim #{claim_id} is '{r['status']}' and can't be denied."
    conn.execute("UPDATE claims SET status = 'rejected', reason = ?, reviewed_at = ? WHERE id = ?",
                 (reason, now, claim_id))
    # a rejected claim gives the policy its claim back
    conn.execute("UPDATE policies SET claims_used = MAX(0, claims_used - 1) WHERE id = ?", (r["policy_id"],))
    return True, f"Claim #{claim_id} denied."


def action_approve_claim(conn, claim_id, now, drug=None, payout=None, odx=None):
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] != "needs_review":
        return False, f"Claim #{claim_id} is '{r['status']}'; only claims needing review can be approved."
    pol = conn.execute("SELECT * FROM policies WHERE id = ?", (r["policy_id"],)).fetchone()
    drug = (str(drug).strip().lower() or None) if drug else (r["drug"] or None)
    if drug and drug not in CLAIM_DRUGS:
        return False, f"Unknown drug. Use one of: {', '.join(CLAIM_DRUGS)}."
    if not drug:
        drug = "xanax" if pol["policy_type"] in XANAX_TYPES else pol["policy_type"]
    try:
        odx_flag = parse_odx_flag(odx)
    except ValueError as e:
        return False, str(e)
    total, breakdown = calc_payout(conn, pol, drug, r["created_at"], odx=odx_flag)
    if payout is not None:
        p = to_int(payout)
        if p is None or p < 0:
            return False, "Payout override must be a whole number of Xanax."
        breakdown["override"] = p
        breakdown["calculated_total"] = total
        total = breakdown["total"] = p
    conn.execute("""UPDATE claims SET status = 'pending', drug = ?, payout = ?, payout_json = ?, reviewed_at = ?
                    WHERE id = ?""", (drug, total, json.dumps(breakdown), now, claim_id))
    return True, f"Claim #{claim_id} approved: {total} Xanax to pay."


def action_unmatched(conn, item_id, new_status, note, now):
    r = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (item_id,)).fetchone()
    if r is None:
        return False, "Unmatched payment not found."
    if r["status"] != "open":
        return False, f"Unmatched payment #{item_id} is already '{r['status']}'."
    conn.execute("UPDATE unmatched_payments SET status = ?, note = ?, resolved_at = ? WHERE id = ?",
                 (new_status, (str(note or "").strip()[:300] or None), now, item_id))
    return True, f"Unmatched payment #{item_id} marked {new_status}."


def action_refund_policy(conn, policy_id, now):
    r = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    if r is None:
        return False, "Policy not found."
    if r["status"] != "rejected" or r["refund_status"]:
        return False, f"Policy #{policy_id} is not a rejected policy awaiting a refund."
    conn.execute("UPDATE policies SET refund_status = 'refunded', refunded_at = ? WHERE id = ?", (now, policy_id))
    return True, f"Policy #{policy_id} marked refunded ({r['premium']} Xanax)."


# ----------------------------------------------------------------------------- HTTP helpers
def err(message, status=400):
    return jsonify({"error": message}), status


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def make_admin_token(player_id, now=None):
    exp = int(now or time.time()) + ADMIN_TOKEN_TTL
    msg = f"{player_id}.{exp}"
    sig = hmac.new(_ADMIN_SECRET, msg.encode(), hashlib.sha256).hexdigest()
    return f"{msg}.{sig}", exp


def verify_admin_token(token):
    try:
        pid, exp, sig = str(token).split(".")
        good = hmac.new(_ADMIN_SECRET, f"{pid}.{exp}".encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, good) and int(exp) > time.time() and int(pid) == OWNER_ID:
            return int(pid)
    except (ValueError, TypeError):
        pass
    return None


def require_owner():
    """Owner check for admin routes: a signed session token (Authorization: Bearer ...), or the owner's
    Torn key in the JSON body (verified with Torn, never stored). Returns None if OK, else an error response."""
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("X-Admin-Token")
    if token:
        if verify_admin_token(token):
            return None
        return err("Owner session expired. Validate your API key again.", 401)
    data = json_body() or {}
    if not data.get("api_key"):
        return err("Owner authentication required.", 401)
    try:
        player_id, _, *_ = torn_user(data.get("api_key"))
    except TornError as e:
        return err(str(e))
    if player_id != OWNER_ID:
        return err("Only the owner can do this.", 403)
    return None


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return resp


@app.errorhandler(404)
def not_found(_e):
    return err("Not found", 404)


@app.errorhandler(405)
def bad_method(_e):
    return err("Method not allowed", 405)


@app.errorhandler(500)
def server_error(_e):
    return err("Internal server error", 500)


# ----------------------------------------------------------------------------- routes
@app.get("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


def public_api_base():
    v = os.environ.get("PUBLIC_API_BASE", "").strip().rstrip("/")
    return v if re.match(r"^https?://[^\s\"'<>]+$", v) else ""


@app.get("/config.js")
def config_js():
    """Optional API_BASE override for the page (env PUBLIC_API_BASE). Empty = same origin as the page."""
    body = "window.OD_CONFIG = " + json.dumps({"apiBase": public_api_base()}) + ";\n"
    return Response(body, mimetype="application/javascript", headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def healthz():
    try:
        conn = db()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        ok = True
    except sqlite3.Error:
        ok = False
    return jsonify({"ok": ok, "poller_running": _bg_started, "owner_key_configured": bool(load_owner_key()),
                    "last_payment_check": int(_last_poll) or None, "last_overdose_check": int(_last_od_poll) or None,
                    "stats_api": _stats_api}), (200 if ok else 503)


@app.get("/api/status")
def sales_status():
    conn = db()
    sales_open, message = get_sales(conn)
    conn.close()
    return jsonify({"sales_open": sales_open, "message": "" if sales_open else message})


@app.post("/api/admin/sales")
def admin_sales():
    """Owner-only sales switch. Body: {api_key, sales_open: bool, message?} (or an owner session token)."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    if not isinstance(data.get("sales_open"), bool):
        return err("sales_open must be true or false.")
    problem = require_owner()  # key is never stored or logged
    if problem:
        if problem[1] == 403:
            return err("Only the owner can change sales.", 403)
        return problem
    conn = db()
    with conn:
        set_sales(conn, data["sales_open"], data.get("message"))
        sales_open, message = get_sales(conn)
    conn.close()
    log.info("Sales turned %s from the page", "ON" if sales_open else "OFF")
    return jsonify({"success": True, "sales_open": sales_open, "message": "" if sales_open else message})


@app.post("/api/admin/login")
def admin_login():
    """Body: {api_key}. Verifies the key belongs to OompaX with Torn and returns a 30-minute session token."""
    data = json_body()
    if data is None or not data.get("api_key"):
        return err("api_key is required.")
    try:
        player_id, _, *_ = torn_user(data.get("api_key"))
    except TornError as e:
        return err(str(e))
    if player_id != OWNER_ID:
        return err("Only the owner can open the dashboard.", 403)
    token, exp = make_admin_token(player_id)
    return jsonify({"success": True, "token": token, "expires_at": exp})


def _admin_action(fn, *args):
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        with conn:
            ok, msg = fn(conn, *args, now) if fn is not action_approve_claim else fn(conn, args[0], now, *args[1:])
    finally:
        conn.close()
    return (jsonify({"success": True, "message": msg}) if ok else err(msg, 409 if "not found" not in msg.lower() else 404))


@app.route("/api/admin/dashboard", methods=["GET", "POST"])
def admin_dashboard():
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(dashboard(conn, int(time.time())))
    finally:
        conn.close()


@app.route("/api/admin/<what>", methods=["GET", "POST"])
def admin_list(what):
    lists = {"claims": lambda c, n: list_claims(c, request.args.get("which", "open")),
             "unmatched": lambda c, n: list_unmatched(c, request.args.get("which", "open")),
             "refunds": lambda c, n: list_refunds(c), "overdoses": lambda c, n: list_overdoses(c, 200),
             "pending": list_pending_payments, "summary": summary}
    paged = {"claims": query_claims, "unmatched": query_unmatched, "policies": query_policies,
             "payments": query_payments, "pending": query_payments}
    if what not in lists and what not in paged:
        return err("Not found", 404)
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        try:
            flt = parse_admin_filters(request.args, now=now)
        except FilterError as e:
            return err(str(e))
        if flt["requested"] and what in paged:
            which = flt.get("which") or ("open" if what in ("claims", "unmatched") else None)
            if what in ("claims", "unmatched"):
                return jsonify(paged[what](conn, now, flt, which=which))
            return jsonify(paged[what](conn, now, flt))
        if what in lists:
            return jsonify(lists[what](conn, now))
        return jsonify(paged[what](conn, now, flt))
    finally:
        conn.close()


@app.route("/api/admin/reports", methods=["GET", "POST"])
def admin_reports_index():
    problem = require_owner()
    if problem:
        return problem
    return jsonify({"reports": [{"name": n, "title": t, "description": d} for n, t, d in report_spec()]})


@app.route("/api/admin/reports/<name>", methods=["GET", "POST"])
def admin_report(name):
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        try:
            flt = parse_admin_filters(request.args, now=now)
            return jsonify(build_report(conn, name, flt, now))
        except FilterError as e:
            return err(str(e), 404 if "Unknown report" in str(e) else 400)
    finally:
        conn.close()


@app.route("/api/admin/export/<name>.csv", methods=["GET", "POST"])
def admin_export_csv(name):
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        try:
            flt = parse_admin_filters(request.args, now=now)
            report = build_report(conn, name, flt, now)
        except FilterError as e:
            return err(str(e), 404 if "Unknown report" in str(e) else 400)
        body = report_to_csv(report)
        fname = csv_filename(name, now)
        return Response(body, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"',
                                 "Cache-Control": "no-store"})
    finally:
        conn.close()


@app.post("/api/admin/claims/<int:claim_id>/<action>")
def admin_claim_action(claim_id, action):
    data = json_body() or {}
    if action == "paid":
        return _admin_action(action_pay_claim, claim_id)
    if action in ("reject", "deny"):
        return _admin_action(action_reject_claim, claim_id, data.get("reason"))
    if action == "approve":
        return _admin_action(action_approve_claim, claim_id, data.get("drug"), data.get("payout"), data.get("odx"))
    return err("Not found", 404)


@app.post("/api/admin/unmatched/<int:item_id>/<action>")
def admin_unmatched_action(item_id, action):
    if action not in ("refunded", "ignored"):
        return err("Not found", 404)
    return _admin_action(action_unmatched, item_id, action, (json_body() or {}).get("note"))


@app.post("/api/admin/refunds/<int:policy_id>/refunded")
def admin_refund_action(policy_id):
    return _admin_action(action_refund_policy, policy_id)


@app.post("/api/admin/check-now")
def admin_check_now():
    problem = require_owner()
    if problem:
        return problem
    activated = poll_once(blocking=False, overdoses=False)
    threading.Thread(target=poll_overdoses, daemon=True).start()
    return jsonify({"success": True, "activated": activated,
                    "message": "Payment check done; overdose check started."})


@app.get("/api/loyalty/<player_id>")
def loyalty(player_id):
    pid = to_int(player_id)
    clean, bonus = 0, 0
    if pid is not None:
        conn = db()
        clean, bonus = loyalty_at(conn, pid, int(time.time()))
        conn.close()
    return jsonify({"clean_policies_90d": clean, "bonus_xanax": bonus})


@app.get("/api/history/<player_id>")
def history(player_id):
    """Bare JSON array (the page uses history.length / history.map). Newest first."""
    pid = to_int(player_id)
    if pid is None:
        return jsonify([])
    conn = db()
    has_pending = conn.execute("SELECT 1 FROM policies WHERE player_id = ? AND status = 'pending' LIMIT 1",
                               (pid,)).fetchone()
    conn.close()
    if has_pending and load_owner_key() and time.time() - _last_poll >= ON_DEMAND_MIN_GAP:
        poll_once(blocking=False, overdoses=False)  # on-demand payment check, rate limited
    now = int(time.time())
    conn = db()
    rows = conn.execute("SELECT * FROM policies WHERE player_id = ? ORDER BY id DESC", (pid,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        st = status_of(r, now)
        out.append({
            "id": r["id"], "policy_type": r["policy_type"], "message": r["message"],
            "premium": r["premium"], "xanax_sent": r["xanax_sent"],
            "created_at": r["created_at"], "paid_at": r["paid_at"], "end_time": r["end_time"] or None,
            "max_claims": r["max_claims"], "claims_used": r["claims_used"],
            "has_overdose_x": bool(r["has_overdose_x"]),
            "status": st, "status_label": STATUS_LABELS.get(st, st.title()), "note": r["note"],
            "active": int(st == "active"), "claimable": int(bool(claimable(r, now))),
        })
    return jsonify(out)


@app.post("/api/register")
def register():
    """Create a policy. Normal players: status 'pending' until the Xanax payment is seen.
    OompaX with test_mode: instantly active (Test Purchase)."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    policy_type = data.get("policy_type")
    cfg = POLICIES.get(policy_type)
    if cfg is None:
        return err(f"Unknown policy type. Valid: {', '.join(POLICIES)}.")
    if str(data.get("message", "")).strip() != cfg["message"]:
        return err(f"Wrong message. Required message: {cfg['message']}")
    premium = to_int(data.get("premium"))
    allowed = [cfg["base"] * m for m in cfg["mults"]]
    if premium not in allowed:
        return err(f"Invalid Xanax amount for {policy_type}. Allowed: {', '.join(map(str, allowed))}.")
    if "xanax_sent" in data and to_int(data.get("xanax_sent")) != premium:
        return err("xanax_sent must equal premium.")
    player_id = to_int(data.get("player_id"))
    if player_id is None or player_id <= 0:
        return err("Invalid player_id.")
    test_mode = bool(data.get("test_mode")) and player_id == OWNER_ID
    conn = db()
    sales_open, pause_message = get_sales(conn)
    conn.close()
    if not sales_open and not test_mode:  # owner's Test Purchase still works while paused
        return err(pause_message, 503)
    try:
        key_player, name, odx, faction = torn_user(data.get("api_key"))  # raw key is never stored
    except TornError as e:
        return err(str(e))
    if key_player != player_id:
        return err("API key does not belong to this player.", 403)
    fac_id, fac_name = faction if faction else (None, None)

    now = int(time.time())
    conn = db()
    try:
        with conn:
            problem = check_rules(conn, player_id, policy_type, now)
            if problem:
                return err(problem, 409)
            cur = conn.execute(
                """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent,
                                         created_at, end_time, max_claims, has_overdose_x, status, duration_hours,
                                         test_mode, faction_id, faction_name, odx_detected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'pending', ?, ?, ?, ?, ?)""",
                (player_id, name, policy_type, cfg["message"], premium, premium, now,
                 cfg["max_claims"], int(odx), cfg["hours"], int(test_mode),
                 fac_id, fac_name, now if odx else None))
            policy_id = cur.lastrowid
            if test_mode:
                row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
                activate(conn, row, now, now)
            row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    finally:
        conn.close()
    # Purchase baseline + rolling tracker: snapshot the player's public counters now (owner key, best effort).
    try:
        src = "activation" if status_of(row, now) == "active" else "registration"
        snapshot_player(player_id, budget_timeout=0, purchase_policy_id=policy_id, purchase_source=src)
    except Exception:
        log.exception("Registration snapshot failed")
    return jsonify({"success": True, "policy_id": policy_id, "policy_type": policy_type,
                    "status": status_of(row, now), "required_message": cfg["message"], "premium_xanax": premium,
                    "send_to": f"OompaX [{OWNER_ID}]", "pay_within_hours": PENDING_TTL // 3600,
                    "has_overdose_x": odx, "end_time": row["end_time"] or None, "max_claims": cfg["max_claims"]})


def file_manual_claim(conn, policy, event_text, now, stats=None, fetch_error=None, faction=None, faction_error=None):
    """Core of POST /api/claim/manual. Call inside a transaction. Returns
    ('already', claim_id, message) | ('ok', claim_id, message) | ('error', message, http_status).

    `now` and `stats` are injectable so tests can use the real November 2026 event strings.
    """
    events = parse_overdose_events(event_text)
    if not events:
        return "error", NOT_AN_OD_EVENT, 400
    parsed = choose_overdose_event(events, policy, now)
    auto = find_matching_auto_claim(conn, policy["id"], parsed, now)
    if auto:  # this overdose was already filed automatically: link, don't count it twice
        updates = ["manual_ack = 1", "manual_text = ?"]
        args = [event_text[:5000]]
        if parsed.get("od_time") and (not auto["od_time"] or auto["window_start"]):
            updates.append("od_time = ?")
            args.append(parsed["od_time"])
        if parsed.get("drug") and not auto["drug"]:
            updates.append("drug = ?")
            args.append(parsed["drug"])
        args.append(auto["id"])
        conn.execute(f"UPDATE claims SET {', '.join(updates)} WHERE id = ?", args)
        return ("already", auto["id"],
                f"Claim #{auto['id']} for this overdose was already filed automatically. "
                "Payouts are sent within 8 hours.")
    ok, problem = assess_manual_claim(policy, parsed, now)
    if not ok:
        return "error", problem, 409
    if not claimable(policy, now):
        return "error", "This policy is not active or has no claims left.", 409
    drug = parsed.get("drug") or ("xanax" if policy["policy_type"] in XANAX_TYPES else policy["policy_type"])
    display = DRUG_DISPLAY.get(drug, parsed.get("item") or drug)
    if parsed.get("od_time"):
        note = f"Manual claim: overdose on {display} at {format_tct(parsed['od_time'])} TCT."
    else:
        note = f"Manual claim: overdose on {display} (no time in the pasted event)."
        if policy["end_time"] and policy["end_time"] <= now:
            note += " Filed after coverage ended."
    at = parsed.get("od_time") or now
    payout, breakdown = calc_payout(conn, policy, drug, at)
    # Confirm only when counters support the claim AND the event has a time inside coverage.
    # No timestamp: still saved, but as needs_review (the time cannot be verified).
    # Counters that don't support the claim, or a failed fetch: also needs_review. Never auto-pay.
    verdict, info = verify_claim_counters(conn, policy, drug, now, stats=stats, fetch_error=fetch_error)
    if parsed.get("od_time") and verdict == "confirmed":
        status = "pending"
    else:
        status = "needs_review"
        if parsed.get("od_time") is None and verdict == "confirmed":
            info = dict(info)
            info["reason"] = (info.get("reason") or "") + "; no time in the pasted event, so this still needs review"
    status, note = _apply_verification(status, note, verdict, info)
    if faction is None and faction_error is None:
        faction, faction_error = read_player_faction(policy["player_id"], now)
    status, note, breakdown = apply_odx_check(status, note, breakdown, policy, faction=faction, fetch_error=faction_error)
    cur = conn.execute(
        """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, drug,
                               od_time, payout, payout_json, note, verify_verdict, verify_json)
           VALUES (?, ?, ?, ?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?)""",
        (policy["id"], policy["player_id"], event_text[:5000], status, now, drug, parsed.get("od_time"),
         payout, json.dumps(breakdown), note, verdict, json.dumps(info)))
    conn.execute("UPDATE policies SET claims_used = claims_used + 1 WHERE id = ?", (policy["id"],))
    return "ok", cur.lastrowid, f"Claim #{cur.lastrowid} submitted. Payouts are sent within 8 hours."


@app.post("/api/claim/manual")
def manual_claim():
    """Body: {api_key, policy_id, event_text}. The paste must be a Torn overdose event.
    Parsed drug, time and payout are stored for the owner; counters are checked against the
    purchase baseline. Already auto-filed overdoses are linked, not double-counted."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    policy_id = to_int(data.get("policy_id"))
    if policy_id is None:
        return err("Please select an active policy.")
    event_text = str(data.get("event_text") or "").strip()
    if not event_text:
        return err("Please paste your overdose event.")
    try:
        player_id, _, *_ = torn_user(data.get("api_key"))
    except TornError as e:
        return err(str(e))

    now = int(time.time())
    conn = db()
    try:
        row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
        if row is None or row["player_id"] != player_id:
            return err("Policy not found for this player.", 404)
        # Fetch counters (and faction, if needed) before the write transaction so a slow Torn
        # call doesn't hold the DB lock.
        stats, fetch_error = read_fresh_stats(player_id, now)
        prefetch_player_faction(player_id, now)
        with conn:
            kind, a, b = file_manual_claim(conn, row, event_text, now, stats=stats, fetch_error=fetch_error)
    finally:
        conn.close()
    if kind == "error":
        return err(a, b)
    if kind == "already":
        return jsonify({"success": True, "claim_id": a, "already_filed": True, "message": b})
    return jsonify({"success": True, "claim_id": a, "message": b})


# ----------------------------------------------------------------------------- CLI
def cli_confirm(policy_id):
    """Owner fallback: mark a pending/unpaid policy as paid now."""
    now = int(time.time())
    conn = db()
    try:
        with conn:
            row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
            if row is None:
                print(f"No policy with id {policy_id}.")
                return 1
            if row["status"] not in ("pending", "unpaid", "rejected"):
                print(f"Policy {policy_id} is '{status_of(row, now)}', not awaiting payment.")
                return 1
            ok, msg = activate(conn, row, now, now)
    finally:
        conn.close()
    if ok:
        try:
            snapshot_after_activation([policy_id])
        except Exception:
            log.exception("Activation snapshot failed")
    print(f"Policy {policy_id} ({row['policy_type']}, player {row['player_id']}): "
          + ("activated." if ok else f"NOT activated: {msg}"))
    return 0 if ok else 1


def cli_sales(arg):
    conn = db()
    with conn:
        if arg in ("on", "off"):
            set_sales(conn, arg == "on")
        sales_open, message = get_sales(conn)
    conn.close()
    print("Sales are " + ("ON (open)." if sales_open else f"OFF (paused). Message: {message}"))
    return 0


def _ts(t):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) + " TCT" if t else "-"


def cli_owner(args):
    """Owner lists and actions from the terminal. Returns an exit code."""
    cmd, rest = args[0], args[1:]
    now = int(time.time())
    conn = db()
    try:
        if cmd == "summary":
            for k, v in summary(conn, now).items():
                print(f"{k:24} {_ts(v) if k.startswith('last_') else v}")
            return 0
        if cmd == "claims":
            rows = list_claims(conn, "all" if rest[:1] == ["all"] else "open")
            print(f"{len(rows)} claim(s)" + ("" if rest[:1] == ["all"] else " to pay or review"))
            for c in rows:
                print(f"#{c['id']:<5} {c['status_label']:13} {c['player_name'] or '?'} [{c['player_id']}] "
                      f"{c['policy_type']} #{c['policy_id']} drug={c['drug'] or '?'} OD {_ts(c['od_time'])} "
                      f"payout={c['payout'] if c['payout'] is not None else '?'} ({c['source']})")
                if c["payout_breakdown"]:
                    print(f"       {c['payout_breakdown'].get('formula', '')}")
                if c.get("verification"):
                    print(f"       {c['verification']}")
                if c.get("odx_summary"):
                    print(f"       {c['odx_summary']}")
                if c.get("send_line"):
                    print(f"       {c['send_line']}")
                    print(f"       {c['send_url']}")
                if c["note"]:
                    print(f"       {c['note']}")
                print(f"       {c['profile_url']}")
            return 0
        if cmd == "unmatched":
            rows = list_unmatched(conn, "all" if rest[:1] == ["all"] else "open")
            print(f"{len(rows)} unmatched payment(s)")
            for u in rows:
                print(f"#{u['id']:<5} {u['status']:8} {_ts(u['event_time'])} {u['sender_name']} "
                      f"[{u['sender_id'] or '?'}] {u['qty'] or '?'}x {u['item']} msg={u['message']!r}: {u['reason']}")
            return 0
        if cmd == "refunds":
            rows = list_refunds(conn)
            print(f"{len(rows)} rejected paid policie(s) awaiting refund")
            for r in rows:
                print(f"policy #{r['policy_id']:<5} {r['player_name']} [{r['player_id']}] {r['policy_type']} "
                      f"{r['premium']} Xanax paid {_ts(r['paid_at'])}: {r['reason']}")
            return 0
        if cmd == "overdoses":
            for o in list_overdoses(conn, 50):
                print(f"{_ts(o['detected_at'])} {o['player_name'] or '?'} [{o['player_id']}] OD#{o['od_count']} "
                      f"drug={o['drug'] or '?'} -> {o['outcome']} claim={o['claim_id'] or '-'}: {o['note']}")
            return 0
        if cmd == "reports":
            print("Reports and list exports:")
            for n, title, desc in report_spec():
                print(f"  {n:28} {title} — {desc}")
            print("Usage: python app.py report <name> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--csv file]")
            return 0
        if cmd == "report":
            try:
                name, flt, csv_path = parse_report_argv(rest)
                report = build_report(conn, name, flt, now)
            except FilterError as e:
                print(e)
                return 2
            text = format_report_text(report)
            if csv_path:
                with open(csv_path, "w", encoding="utf-8") as f:
                    f.write(report_to_csv(report))
                print(f"Wrote {csv_path}")
            print(text, end="")
            return 0
        def _approve():
            # approve <id> [drug] [payout] [odx=on|off]
            drug = payout = odx = None
            for tok in rest[1:]:
                try:
                    flag = parse_odx_flag(tok)
                except ValueError:
                    flag = None
                    looks_odx = tok.lower() in ("on", "off") or tok.lower().startswith("odx=")
                    if looks_odx:
                        print("Overdose X override must be on or off.")
                        return False, "Overdose X override must be on or off."
                else:
                    if flag is not None or tok.lower() in ("on", "off") or tok.lower().startswith("odx="):
                        odx = flag
                        continue
                if drug is None and tok.lower() in CLAIM_DRUGS:
                    drug = tok.lower()
                    continue
                if payout is None and to_int(tok) is not None:
                    payout = tok
                    continue
                return False, f"Unknown approve argument {tok!r}."
            return action_approve_claim(conn, to_int(rest[0]), now, drug, payout, odx)
        actions = {
            "pay": (1, lambda: action_pay_claim(conn, to_int(rest[0]), now)),
            "reject": (2, lambda: action_reject_claim(conn, to_int(rest[0]), " ".join(rest[1:]), now)),
            "deny": (2, lambda: action_reject_claim(conn, to_int(rest[0]), " ".join(rest[1:]), now)),
            "approve": (1, _approve),
            "refund-unmatched": (1, lambda: action_unmatched(conn, to_int(rest[0]), "refunded", " ".join(rest[1:]), now)),
            "ignore-unmatched": (1, lambda: action_unmatched(conn, to_int(rest[0]), "ignored", " ".join(rest[1:]), now)),
            "refunded": (1, lambda: action_refund_policy(conn, to_int(rest[0]), now)),
        }
        if cmd in actions:
            need, fn = actions[cmd]
            if len(rest) < need or to_int(rest[0]) is None:
                print(CLI_USAGE)
                return 2
            with conn:
                ok, msg = fn()
            print(msg)
            return 0 if ok else 1
        print(CLI_USAGE)
        return 2
    finally:
        conn.close()


CLI_USAGE = """Usage: python app.py <command>
  (no command)                     run the server
  sales on|off|status              sales switch
  confirm <policy_id>              activate a paid policy by hand
  poll                             check payments and overdoses now
  odcheck                          check overdoses now
  summary                          totals: pending, active, Xanax owed/received
  claims [all]                     claims to pay / to review (all = include paid and denied)
  pay <claim_id>                   mark a claim paid
  reject <claim_id> <reason>       deny a claim (alias: deny)
  deny <claim_id> <reason>         deny a claim
  approve <claim_id> [drug] [payout] [odx=on|off]
                                   approve a claim that needs review
  unmatched [all]                  Xanax received that matched no policy
  refund-unmatched <id> [note]     mark an unmatched payment refunded
  ignore-unmatched <id> [note]     mark an unmatched payment ignored
  refunds                          rejected paid policies awaiting a refund
  refunded <policy_id>             mark a rejected policy refunded
  overdoses                        recent detected overdoses
  reports                          list owner reports and CSV exports
  report <name> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--csv file]
                                   print (or save) a report; also --q --type --status
                                   --claim-status --date-field --period"""

OWNER_COMMANDS = {"summary", "claims", "unmatched", "refunds", "overdoses", "pay", "reject", "deny", "approve",
                  "refund-unmatched", "ignore-unmatched", "refunded", "reports", "report"}

init_db()

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help", "help"):
        print(CLI_USAGE)
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "sales":
        if len(sys.argv) != 3 or sys.argv[2] not in ("on", "off", "status"):
            sys.exit("Usage: python app.py sales on|off|status")
        sys.exit(cli_sales(sys.argv[2]))
    if len(sys.argv) >= 2 and sys.argv[1] == "confirm":
        if len(sys.argv) != 3 or to_int(sys.argv[2]) is None:
            sys.exit("Usage: python app.py confirm <policy_id>")
        sys.exit(cli_confirm(to_int(sys.argv[2])))
    if len(sys.argv) >= 2 and sys.argv[1] in ("poll", "odcheck"):
        if not load_owner_key():
            sys.exit("No owner key configured (TORN_OWNER_KEY or owner_key.txt).")
        if sys.argv[1] == "poll":
            print("Activated policies:", poll_once(overdoses=False) or "none")
        res = poll_overdoses()
        print("Overdoses detected:", ", ".join(f"player {r[0]} #{r[1]} -> {r[2]}" for r in res) or "none")
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] in OWNER_COMMANDS:
        sys.exit(cli_owner(sys.argv[1:]))
    if len(sys.argv) >= 2:
        sys.exit(CLI_USAGE)
    start_background()
    port = int(os.environ.get("PORT", "5000"))
    print(f"OD Insurance running at http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
__OD_INSURANCE_EOF__
echo "Wrote app.py"

cat > requirements.txt <<'__OD_INSURANCE_EOF__'
flask>=3.0,<4
gunicorn>=23,<28
__OD_INSURANCE_EOF__
echo "Wrote requirements.txt"

cat > gunicorn.conf.py <<'__OD_INSURANCE_EOF__'
"""Gunicorn settings for OD Insurance (Railway or any host).

SQLite and the background payment/overdose poller must run in exactly ONE process, so this is always a
single worker with threads. Start with:  gunicorn -c gunicorn.conf.py app:app
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"
workers = 1                       # never more: one SQLite writer, one poller
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", "8"))
timeout = 60
graceful_timeout = 20
preload_app = False
accesslog = None                  # request URLs never contain keys, but keep logs quiet anyway
errorlog = "-"
loglevel = "info"


def post_worker_init(worker):
    # Start the poller inside the (single) worker. app.start_background() is also guarded by a file lock,
    # so even a misconfigured second worker or replica sharing the volume won't run a second poller.
    from app import start_background
    start_background()
__OD_INSURANCE_EOF__
echo "Wrote gunicorn.conf.py"

cat > Procfile <<'__OD_INSURANCE_EOF__'
web: gunicorn -c gunicorn.conf.py app:app
__OD_INSURANCE_EOF__
echo "Wrote Procfile"

cat > railpack.json <<'__OD_INSURANCE_EOF__'
{
  "$schema": "https://schema.railpack.com",
  "deploy": {
    "startCommand": "gunicorn -c gunicorn.conf.py app:app"
  }
}
__OD_INSURANCE_EOF__
echo "Wrote railpack.json"

cat > .python-version <<'__OD_INSURANCE_EOF__'
3.12
__OD_INSURANCE_EOF__
echo "Wrote .python-version"

cat > .gitignore <<'__OD_INSURANCE_EOF__'
# secrets and data: never commit
owner_key.txt
*.db
*.db-journal
*.db-wal
*.db-shm
.od_poller.lock
backups/
# local environment
venv/
.venv/
__pycache__/
*.pyc
*.zip
__OD_INSURANCE_EOF__
echo "Wrote .gitignore"

cat > .env.example <<'__OD_INSURANCE_EOF__'
# Copy these into Railway > your service > Variables (do not commit real values).
TORN_OWNER_KEY=your-16-character-limited-key
DATA_DIR=/data
# Optional: only if the page is served from a different address than the API
# PUBLIC_API_BASE=https://your-app.up.railway.app
# Optional: keeps the owner dashboard logged in across restarts (any long random string)
# ADMIN_SECRET=change-me-to-a-long-random-string
__OD_INSURANCE_EOF__
echo "Wrote .env.example"

cat > README-DEPLOY.md <<'__OD_INSURANCE_EOF__'
# OD Insurance - public deployment (Railway)

The same files run on the Chromebook (`python app.py`) and on Railway (gunicorn). Nothing here deploys by itself.

## What the app needs in production

| Setting | Value | Why |
| --- | --- | --- |
| Start command | `gunicorn -c gunicorn.conf.py app:app` | Set by `railpack.json` (and `Procfile`). One worker + 8 threads: SQLite and the payment/overdose poller must run once. |
| `PORT` | set by Railway automatically | gunicorn binds `0.0.0.0:$PORT`. |
| Volume | mounted at `/data` | Keeps `od_insurance_v2.db` across deploys. Without it every deploy starts with an empty database. |
| `DATA_DIR` | `/data` | Where the database lives (`DB_PATH` can name the file directly instead). |
| `TORN_OWNER_KEY` | OompaX's 16-character **Limited** Torn key | Payment detection (your events) and overdose detection (players' public drug stats). Never logged or sent to the browser. |
| `ADMIN_SECRET` (optional) | any long random string | Keeps the owner dashboard session valid across restarts. Without it you just validate again after a restart. |
| `PUBLIC_API_BASE` (optional) | e.g. `https://od-insurance.up.railway.app` | Only if the page is hosted somewhere other than the API. Not needed on Railway: the page calls its own address. |
| Replicas | 1 | Never scale out: one database file, one poller. |
| Healthcheck path | `/healthz` | Returns `{"ok": true, "poller_running": true, ...}`. |

## Option A: deploy from a GitHub repository (recommended)

1. Create a **private** GitHub repository and upload the contents of `od-insurance-railway/` (or unzip
   `od-insurance-railway.zip`). The `.gitignore` keeps `owner_key.txt`, databases and `venv/` out of git.
   Never commit your key.
2. On https://railway.com: **New Project → Deploy from GitHub repo →** pick the repository.
   Railway builds it with Railpack (Python from `.python-version`, packages from `requirements.txt`, start command
   from `railpack.json`).
3. Add the volume: on the project canvas, right-click the service → **Attach volume** (or press Cmd/Ctrl+K and
   search "volume"), mount path **`/data`**.
4. Service → **Variables**: add `TORN_OWNER_KEY` = your Limited key and `DATA_DIR` = `/data`
   (optional: `ADMIN_SECRET`).
5. Service → **Settings → Networking → Generate Domain**. If Railway asks for a port, leave the default (it uses `$PORT`).
6. Service → **Settings → Deploy**: Healthcheck Path = `/healthz`; keep replicas at 1.
7. Redeploy if Railway didn't already (Deployments → Redeploy), then verify (below).

## Option B: deploy from the terminal with `railway up`

```bash
npm install -g @railway/cli        # or: brew install railway
railway login
cd od-insurance-railway
railway init                       # create a new project
railway up                         # upload and build this folder (creates the service)
railway volume add --mount-path /data
railway variable set DATA_DIR=/data
printf '%s' 'YOUR_LIMITED_KEY' | railway variable set TORN_OWNER_KEY --stdin
railway domain                     # generates https://<name>.up.railway.app
```

Then set Healthcheck Path `/healthz` in the dashboard (Settings → Deploy) and run `railway up` again.

## Verify

1. `https://<your-domain>/healthz` shows `"ok": true`, `"poller_running": true`, `"owner_key_configured": true`.
2. `https://<your-domain>/config.js` shows `window.OD_CONFIG = {"apiBase": ""};` (empty = same address as the page).
3. Open `https://<your-domain>/` on your phone using mobile data. All 7 policy cards load.
4. Validate with OompaX's key: the Sales toggle and the **Owner Dashboard** appear. "Last payment check" updates
   within about a minute.
5. Have a friend buy the cheapest policy (LSD, 1 Xanax, message `OD LSD`); it should turn Active within about a minute
   and appear in the dashboard.
6. Logs (Deployments → View logs) show `Background poller started` once and no `Payment check failed` lines.

## Owner commands on Railway

Open a shell in the running service (`railway ssh`), then:

```bash
python app.py summary
python app.py claims          # pay / reject <id> <reason> / approve <id> [drug] [payout]
python app.py unmatched       # refund-unmatched <id> / ignore-unmatched <id>
python app.py refunds         # refunded <policy_id>
python app.py sales off       # sales on / sales status
```

## Moving existing Chromebook data to Railway (optional)

Stop the Chromebook server, then upload the database to the volume and redeploy:

```bash
railway volume files upload ~/od-insurance/od_insurance_v2.db /od_insurance_v2.db --overwrite
```

## Notes

- Railway's `railway.json` (Config as Code) is deprecated and can't be used by new services, so the start command
  lives in `railpack.json`/`Procfile` and the healthcheck/replica settings are set in the dashboard.
- The poller is guarded twice: once per process and by a file lock next to the database, so a second worker or an
  overlapping deployment on the same volume will not run a second poller.
- Torn calls with the owner key are capped at 30 per minute (Torn allows 100). The poller uses at most 21 a minute.
__OD_INSURANCE_EOF__
echo "Wrote README-DEPLOY.md"

# Owner key (OompaX's own Torn API key, Limited access) - lets the server detect Xanax payments and overdoses.
if [ ! -s owner_key.txt ] && [ -z "${TORN_OWNER_KEY:-}" ]; then
  echo
  echo "Optional: paste OompaX's Torn API key (Limited access) so payments and overdoses are detected automatically."
  OWNER_KEY=""
  read -rsp "OompaX's Torn API key (input hidden, press Enter to skip): " OWNER_KEY || true
  echo
  OWNER_KEY="$(printf '%s' "$OWNER_KEY" | tr -d '[:space:]')"
  if [ -z "$OWNER_KEY" ]; then
    echo "Skipped. Without it, confirm payments by hand: python app.py confirm <policy_id>"
  elif printf '%s' "$OWNER_KEY" | grep -Eq '^[A-Za-z0-9]{16}$'; then
    (umask 077; printf '%s\n' "$OWNER_KEY" > owner_key.txt)
    chmod 600 owner_key.txt
    echo "Saved owner_key.txt (permissions 600)."
  else
    echo "That doesn't look like a 16-character Torn API key; not saved."
  fi
  unset OWNER_KEY
fi
[ -f owner_key.txt ] && chmod 600 owner_key.txt

venv_fail() {
  echo
  echo "ERROR: could not create the Python virtual environment."
  echo "Run this, then run install.sh again:"
  echo "  sudo apt update && sudo apt install -y python3-venv"
  exit 1
}
if [ ! -x venv/bin/python ] || ! venv/bin/python -m pip --version >/dev/null 2>&1; then
  echo "Creating virtual environment in $DIR/venv ..."
  python3 -m venv venv || venv_fail
  venv/bin/python -m pip --version >/dev/null 2>&1 || venv_fail
fi
venv/bin/python -m pip install --upgrade pip >/dev/null 2>&1 || true
venv/bin/python -m pip install -r requirements.txt
venv/bin/python -c "import flask, gunicorn" || { echo "ERROR: Flask/gunicorn did not install."; exit 1; }

echo
echo "Installed. Data is kept in od_insurance_v2.db (existing records are migrated automatically on start;"
echo "the installer also copies the current database to backups/ first)."
echo "To add the owner key later (only on this computer, never share it):"
echo "  cd ~/od-insurance && (umask 077; read -rsp 'Key: ' K; echo; printf '%s\n' \"\$K\" > owner_key.txt) && chmod 600 owner_key.txt"
echo "  (or start the server with: TORN_OWNER_KEY=yourkey python app.py)"
echo
echo "To start the server:"
echo "  cd ~/od-insurance && source venv/bin/activate && python app.py"
echo "Then open http://localhost:5000 in Chrome. Press Ctrl+C in the terminal to stop it."
echo "Validate with OompaX's key to see the Owner Dashboard (claims to pay, Send Xanax, reports, unmatched payments, refunds)."
echo "Owner commands: python app.py help   (summary, claims, pay, deny, approve, reports, report, unmatched, refunds, sales, confirm, poll)"
echo "Public hosting (Railway): see README-DEPLOY.md"
