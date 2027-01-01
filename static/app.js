    // Same origin as the page (Flask serves it) unless PUBLIC_API_BASE is set on the server (config.js).
    // Opened as a local file, it falls back to the Chromebook server.
    // t345u: simple customer page (server setting simple_mode; config.js puts "od-simple" on <html>).
    // The Owner link / ?owner=1 opens the owner sign-in modal; after owner sign-in, simple_mode stays on so the page matches the customer view with only the Owner Dashboard added.
    function odSimple() {
      try { return !!(document.documentElement && document.documentElement.classList.contains("od-simple")); } catch (e) { return false; }
    }
    const API_BASE = ((window.OD_CONFIG && window.OD_CONFIG.apiBase) ||
      (/^https?:$/.test(location.protocol) ? location.origin : "http://localhost:5000")).replace(/\/+$/, "");
    // t313u: owner "Railway access" choice, saved in this browser only. Empty/invalid = the page's own address, as before.
    const API_BASE_KEY = "od_api_base";
    function apiBaseCheck(raw) {
      let v = String(raw || "").trim().replace(/\/+$/, "");
      if (!v) return { error: "Enter an address." };
      if (!/^https?:\/\//i.test(v)) return { error: "The address must start with http:// or https://." };
      let u;
      try { u = new URL(v); } catch (e) { return { error: "That is not a valid address." }; }
      if (u.protocol !== "http:" && u.protocol !== "https:") return { error: "Only http:// or https:// addresses are allowed." };
      if (!u.hostname) return { error: "That is not a valid address." };
      if (u.username || u.password) return { error: "Do not put a user name or password in the address." };
      if (u.search || u.hash) return { error: "Use the plain address, without ? or #." };
      const value = (u.origin + u.pathname).replace(/\/+$/, "");
      if (!apiBaseAllowed().includes(value)) {
        return { error: "Only this site, Local (http://localhost:5000) or Railway (https://od-insurance-production.up.railway.app) can be used." };
      }
      return { value };
    }
    // t338: the saved choice must be one of these (the same list the server's connect-src allows), so a value
    // planted in the browser's saved settings can never send requests, keys or owner tokens anywhere else.
    function apiBaseAllowed() {
      const list = [API_BASE, "https://od-insurance-production.up.railway.app", "http://localhost:5000", "http://127.0.0.1:5000"];
      const cfg = window.OD_CONFIG && window.OD_CONFIG.apiBase;
      if (cfg) list.push(String(cfg).replace(/\/+$/, ""));
      return list;
    }
    function apiBaseSaved() {
      try {
        const v = localStorage.getItem(API_BASE_KEY);
        if (!v) return "";
        const c = apiBaseCheck(v);
        return c.value || "";
      } catch (e) { return ""; }
    }
    // t313u: a saved choice replaces the default address in every request. fetch is wrapped once, so all calls
    // built from API_BASE go to the chosen server without changing the API_BASE definition above.
    const API_BASE_DEFAULT = API_BASE;
    const API_BASE_ACTIVE = apiBaseSaved() || API_BASE_DEFAULT;
    if (API_BASE_ACTIVE !== API_BASE_DEFAULT && typeof window.fetch === "function") {
      const odNativeFetch = window.fetch.bind(window);
      window.fetch = function (input, init) {
        if (typeof input === "string" && (input === API_BASE_DEFAULT || input.startsWith(API_BASE_DEFAULT + "/"))) {
          input = API_BASE_ACTIVE + input.slice(API_BASE_DEFAULT.length);
        }
        return odNativeFetch(input, init);
      };
    }

    const policies = [
      { id: "xanax1", name: "Single Xanax", premiumBase: 1, standardPayout: 36, odxPayout: 42, duration: "2 hours", covers: "1 dose of Xanax only", message: "OD XANAX1", maxClaims: 1, noLoyalty: true, multipliers: [1,2,3], tagline: "One Dose. Small Premium. Big Protection.", idealFor: "Big protection for a small premium. Insure your next Xanax dose for just 1 Xanax and receive up to 42 Xanax if you overdose, helping you recover your losses and get back to training sooner." },
      { id: "ecstasy", name: "Single Ecstasy", premiumBase: 1, standardPayout: 22, odxPayout: 26, duration: "2 hours", covers: "Ecstasy only", message: "OD ECSTASY", maxClaims: 1, noLoyalty: true, multipliers: [1,2,3], tagline: "Protect Your Final Jump", idealFor: "Don't let an Ecstasy overdose derail your training investment." },
      { id: "stackcat", name: "Energy Stack Protection", premiumBase: 4, standardPayout: 55, odxPayout: 80, tiers: [[8,10],[15,20],[30,40],[55,80]], duration: "48 hours", message: "OD STACKCAT", maxClaims: 1, multipliers: [1,2,3], costs: {1: 4, 2: 7, 3: 12}, tagline: "The Bigger Your Stack, the Greater Your Protection.", idealFor: "Protect your growing energy investment with progressive overdose coverage that increases with each Xanax dose." , tierRemarks: {2: "Double the protection. Less than double the price. One payment protects your entire stack, with payouts of up to 162 Xanax."} },
      { id: "weekprot", name: "Weekly Premium", premiumBase: 20, standardPayout: 31, odxPayout: 37, duration: "7 days", covers: "Xanax only", message: "OD WEEK", maxClaims: 2, maxDoses: 21, multipliers: [1,2,3], tagline: "Higher individual payout", idealFor: "Ideal for ranked wars, intensive training periods and players who want larger compensation with two full claims per policy." },
      { id: "weekess", name: "Weekly Essential", premiumBase: 11, standardPayout: 16, odxPayout: 20, duration: "7 days", covers: "Xanax only", message: "OD WEEKESS", maxClaims: 2, maxDoses: 21, multipliers: [1,2,3], tagline: "Lower cost option", idealFor: "Protect your daily training with affordable, seven-day Xanax overdose coverage starting at just 11 Xanax. Weekly Essential delivers peace of mind without breaking the bank." },
      { id: "fulljump", name: "Happy Jump Protection", premiumBase: 2, standardPayout: 7, odxPayout: 9, ecstasyPayout: 22, ecstasyOdxPayout: 26, duration: "3 days", covers: "4 Xanax + final Ecstasy", message: "OD Happy Jump", maxClaims: 1, isFullJump: true, multipliers: [1,2,3,4], tagline: "Four Xanax. One Ecstasy. Complete Jump Protection.", idealFor: "Protect your Happy Jump investment from start to finish with three days of coverage for all four Xanax doses and your final Ecstasy. Train with confidence knowing that a covered overdose won't leave you bearing the full financial loss." },
      { id: "monthly", name: "Monthly Protection", premiumBase: 40, standardPayout: 16, odxPayout: 19, duration: "30 days", covers: "Xanax only", message: "OD MONTHLY", maxClaims: 4, doseCap: 85, multipliers: [1,2,3], tagline: "Lower daily insurance cost", idealFor: "Ideal for consistent daily trainers who prefer affordable, continuous protection against multiple overdoses." }
    ];
    // No longer sold; kept so old policies can still be filtered on the owner dashboard.
    const retiredPolicies = [
      { id: "stack48", name: "48-hour Xanax Stack (retired)" },
      { id: "weekly", name: "7-day Xanax (retired)" },
      { id: "lsd", name: "LSD (retired)" },
      { id: "vicodin", name: "Vicodin (retired)" },
      { id: "week1", name: "Weekly Premium (old 10 Xanax tier, OD WEEK1, retired)" },
      { id: "week2", name: "Weekly Premium (old 20 Xanax tier, OD WEEK2, retired)" },
      { id: "week3", name: "Weekly Premium (old 30 Xanax tier, OD WEEK3, retired)" }
    ];
    // t139u: user-facing policy names. Tables that receive the internal policy_type code from the server
    // (history, Claim Bot list, owner dashboard, reports) show the display name; the code itself is unchanged.
    function policyDisplayName(code) {
      const all = policies.concat(retiredPolicies);
      const p = all.find(x => x.id === code);
      return p ? p.name : String(code ?? "");
    }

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
    let keylessSession = false;   // t258u: identified by player ID only (no Custom API Key)

    function getDurationHours(p) {
      if (p.id === "ecstasy" || p.id === "vicodin") return 2;
      if (p.id === "xanax1") return 2;
      if (p.id === "stackcat") return 48;
      if (p.id === "fulljump") return 72;
      if (p.id === "weekprot" || p.id === "weekess") return 168;
      if (p.id === "monthly") return 720;
      return 2;
    }

    // Compact facts block (same field order on every card): Premium (follows the cost selector), Duration, Max claims,
    // Covers, Dose limit. Payouts are shown once, below, by payoutPair().
    function getFacts(p, mult) {
      const rows = [
        ["Premium", `${costOf(p, mult)} Xanax`],
        ["Duration", p.duration],
      ];
      // t206u / t207u / t208u / t209u (display only; backend max_claims and the dose caps are unchanged):
      // the single dose cards (xanax1, ecstasy) and the Stack / Jump cards (stackcat, fulljump) do not show "Max claims";
      // the weekly cards (weekess, weekprot) show neither "Max claims", "Covers" nor "Dose limit"; the Monthly card (monthly)
      // shows neither "Max claims" nor "Covers" (its other rows stay).
      const weekly = p.id === "weekess" || p.id === "weekprot";
      if (p.id !== "monthly" && !weekly && !["xanax1", "ecstasy", "stackcat", "fulljump"].includes(p.id)) rows.splice(2, 0, ["Max claims", String(p.maxClaims)]);
      if (p.covers && !weekly && p.id !== "monthly") rows.push(["Covers", p.covers]);
      if (p.maxDoses && !weekly) rows.push(["Dose limit", `${p.maxDoses} doses (hard cap)`]);
      return rows;
    }

    // Uniform payout labels (t97u): "Standard: X Xanax / ODX: Y Xanax" everywhere payouts are shown on the cards.
    const ODX_LABEL = "ODX";
    function payoutPair(std, odx) {
      return `Standard: ${std} Xanax / ${ODX_LABEL}: ${odx} Xanax`;
    }
    // Cost (Xanax) of a card at a multiplier: base x multiplier, or the card's explicit cost table
    // (Catastrophic Stack: 1x = 4, 2x = 7).
    function costOf(p, mult) {
      return p.costs && p.costs[mult] != null ? p.costs[mult] : p.premiumBase * mult;
    }
    // Selected multiplier for a card; a saved choice that is no longer offered (e.g. 4x / 5x) falls back to 1x.
    function multOf(p) {
      const m = selectedMultipliers[p.id];
      return p.multipliers.includes(m) ? m : 1;
    }

    // Storefront (t140u): cards grouped under four customer-objective sections. Nothing is selected on load; the cost
    // pickers, the premium/payout summary, the REQUIRED MESSAGE box and the Send button only show on the one selected card.
    const STOREFRONT_SECTIONS = [
      { id: "single-dose", title: "Single Dose", ids: ["xanax1", "ecstasy"] },
      { id: "stack-jump", title: "Happy Jump / Stack", ids: ["stackcat", "fulljump"] },
      { id: "weekly", title: "Weekly", ids: ["weekess", "weekprot"] },
      { id: "monthly", title: "Monthly", ids: ["monthly"] }
    ];
    let selectedPolicyId = null;   // only one card is selected at a time; not saved between visits
    // t405u: cards opened by choosing a policy category stay open together (each shows its Select-button panel).
    const categoryOpenIds = new Set();
    const isCardOpen = id => selectedPolicyId === id || categoryOpenIds.has(id);
    // t170u: policy-type groups start collapsed. openSections holds the open ones; userCollapsed holds the ones the visitor
    // closed on purpose (so a selected card inside does not force the group open again on the next re-render).
    const openSections = new Set();
    const userCollapsed = new Set();
    let buyPolicyOpen = false;        // t171u: the outer "Select Your Policy" section starts closed
    let buyPolicyUserCollapsed = false;
    const sectionOfPolicy = pid => { const sec = STOREFRONT_SECTIONS.find(x => x.ids.includes(pid)); return sec ? sec.id : null; };
    const lowestTier = p => Math.min(...p.multipliers);

    // Exact premium + payout for the chosen tier. Same data as registration: costOf() is what sendPremium() sends,
    // the payouts are the card's own payout fields (checked against app.py by the tests).
    // t151u: base (1x) payout shown on the collapsed card, right under the facts block. Same data and labels as the
    // expanded summary (summaryHtml): standardPayout / odxPayout, the Stack tier ladder, the Happy Jump Ecstasy payout.
    function basePayoutHtml(p) {
      const m = lowestTier(p);
      const row = (label, value) => `<div><dt class="text-slate-200 font-normal">${label}</dt><dd class="whitespace-nowrap">${value}</dd></div>`;
      let rows;
      if (p.isFullJump) {
        rows = row("If you OD on Xanax:", payoutPair(p.standardPayout * m, p.odxPayout * m))
             + row("If you OD on Ecstasy:", payoutPair(p.ecstasyPayout * m, p.ecstasyOdxPayout * m));
      } else if (p.tiers) {
        const nth = ["1st", "2nd", "3rd", "4th"];
        rows = p.tiers.map(([st, o], i) => row(`${nth[i]} Xanax:`, payoutPair(st * m, o * m))).join("");
      } else {
        rows = row("Claim Payout:", payoutPair(p.standardPayout * m, p.odxPayout * m));
      }
      return `
            <div class="rounded-lg border-2 border-sky-400 bg-sky-900/40 p-3 -mt-1 mb-3" data-base-payout="${p.id}">
              <p class="text-xs uppercase tracking-wide text-sky-300 mb-1">Base payout (1x)</p>
              <dl class="text-sm font-semibold text-white space-y-1">
                ${rows}
              </dl>
            </div>`;
    }

    function summaryHtml(p, mult) {
      const std = p.standardPayout * mult, odx = p.odxPayout * mult;
      let payout;
      if (p.isFullJump) {
        payout = `
          <p class="text-sm text-slate-200 mb-1"><strong>Claim Payout:</strong></p>
          <div class="text-xs text-slate-200 mt-1 space-y-1">
            <p><strong>If you OD on Xanax:</strong> ${payoutPair(std, odx)}</p>
            <p><strong>If you OD on Ecstasy:</strong> ${payoutPair(p.ecstasyPayout * mult, p.ecstasyOdxPayout * mult)}</p>
          </div>`;
      } else if (p.tiers) {
        const nth = ["1st", "2nd", "3rd", "4th"];
        payout = `
          <div class="text-xs text-slate-200 mt-2 space-y-1">
            <p><strong>Payout depends on which Xanax in your stack caused the OD:</strong></p>
            ${p.tiers.map(([s, o], i) => `<p><strong>${nth[i]} Xanax:</strong> ${payoutPair(s * mult, o * mult)}</p>`).join("")}
          </div>
          ${p.tierRemarks && p.tierRemarks[mult] ? `<p class="text-xs text-sky-200 mt-2">${p.tierRemarks[mult]}</p>` : ""}`;
      } else {
        payout = `<p class="text-sm text-slate-200 mb-1"><strong>Claim Payout:</strong> ${payoutPair(std, odx)}</p>`;
      }
      return `
        <div id="summary-${p.id}" class="rounded-lg border-2 border-sky-400 bg-sky-900/40 p-3 mt-3" aria-live="polite">
          <p class="text-xs uppercase tracking-wide text-sky-300">Your selection</p>
          <p class="text-lg font-bold text-white">Premium: ${costOf(p, mult)} Xanax</p>
          ${payout}
          ${p.noLoyalty ? "" : `<p class="text-xs text-slate-300 mt-2">Your loyalty bonus (if any) is added on top of each claim payout.</p>`}
        </div>`;
    }

    // The "I have Overdose X" box shown above REQUIRED MESSAGE on the selected card, once a key is validated.
    // (odxMode / odxDeclared live next to validateApi, which sets them.)
    function odxCheckboxHtml() {
      if (typeof odSimple === "function" && odSimple()) return "";
      if (typeof odxMode === "undefined" || !currentPlayerId || odxMode === null) return "";
      const locked = odxMode !== "declare";
      const checked = odxMode === "detected" || (odxMode === "declare" && odxDeclared);
      const note = odxMode === "detected" ? "Detected automatically from your key."
        : odxMode === "none" ? "No Overdose X perk found on your key, so Standard payouts apply."
        : odxMode === "public" ? "Overdose X requires a Custom API Key, so Standard payouts apply."
        : "Tick this if you have Overdose X. A declared Overdose X is checked when you claim.";
      return `
              <div id="odx-declare" class="rounded border border-slate-600 bg-slate-800/50 p-2 text-left" data-odx-mode="${odxMode}">
                <label class="flex items-center gap-2 text-sm font-medium text-slate-100 ${locked ? "opacity-80" : "cursor-pointer"}" for="odx-checkbox">
                  <input type="checkbox" id="odx-checkbox" ${checked ? "checked" : ""} ${locked ? "disabled" : ""} data-change="setOdxDeclared" data-args='["$checked"]' class="h-4 w-4 accent-sky-500">
                  <span>I have Overdose X</span>
                </label>
                <p id="odx-note" class="text-xs text-slate-400 mt-1">${note}</p>
              </div>`;
    }
    // t345u: simple mode pay box on the selected card (replaces Purchase Policy; no key or player ID needed).
    function simplePayHtml(p, mult) {
      const paused = !salesOpen;
      const body = paused ? '<p class="text-sm text-amber-200">Sales are paused. Please do not send a payment now.</p>'
        : `<p class="text-sm text-slate-100">Send <strong>${costOf(p, mult)} Xanax</strong> to <a href="https://www.torn.com/profiles.php?XID=4504627" target="_blank" rel="noopener" class="text-sky-400 underline">OompaX [4504627]</a> with the message <strong class="font-mono">${esc(p.message)}</strong>.</p>
                <p class="text-xs text-slate-300 mt-1">Coverage starts immediately upon receipt of your Xanax. No sign-up needed.</p>`;
      return `
              <div id="pay-howto-${p.id}" class="rounded border ${paused ? "border-amber-700 bg-amber-900/40" : "border-sky-600 bg-sky-900/40"} p-2 text-center">
                ${body}
              </div>`;
    }
    function renderPolicies(focusId) {
      const container = document.getElementById("policy-cards");
      const isOwner = currentPlayerId === 4504627;
      const buttonText = isOwner ? "Test Purchase" : (salesOpen ? "Purchase Policy" : "Sales paused");
      const buyDisabled = !salesOpen && !isOwner;  // owner's Test Purchase keeps working while paused

      const renderCard = p => {
        const selected = isCardOpen(p.id);   // t405u
        const mult = multOf(p);
        // Premium row: the chosen tier once selected; before that the lowest cost for cards that have several tiers.
        const facts = getFacts(p, mult);
        // t211u: a collapsed multi-tier card shows just the lowest cost, e.g. "11 Xanax" (the word "From" was removed). Display only.
        if (!selected && p.multipliers.length > 1) facts[0] = ["Premium", `${costOf(p, lowestTier(p))} Xanax`];

        // Rules that always stay visible (they are not tier options).
        let rulesNote = "";
        if (p.tiers) {
          rulesNote = `
            <div class="text-xs text-slate-300 mt-1 mb-2 space-y-1 bg-slate-800/50 p-2 rounded">
              <p>Coverage ends at the first claim or after 48 hours.</p>
              <p>Only the first four Xanax doses are covered.</p>
            </div>`;
        }
        // t213u: the Monthly card no longer shows the 85-dose hard-cap note (display only; the
        // backend dose_cap of 85 is unchanged).

        const toggle = `
            <button type="button" id="select-${p.id}" data-click="togglePolicy" data-args='["${p.id}"]' aria-expanded="${selected}" ${selected ? `aria-controls="panel-${p.id}"` : ""} aria-label="${selected ? "Close" : "Select"} ${p.name}"
              class="w-full mt-2 font-bold py-2 rounded ${selected ? "border border-sky-400 text-sky-200 hover:bg-slate-700" : "bg-sky-600 hover:bg-sky-500 text-white btn"}">${selected ? "Close" : "Select"}</button>`;

        const panel = !selected ? "" : `
          <div id="panel-${p.id}" class="mt-2">
            ${p.multipliers.length > 1 ? `
            <div class="mb-1 mt-1">
              <p class="text-sm font-medium mb-1 text-slate-200">Cost (Xanax):</p>
              <div class="flex flex-wrap gap-2">
                ${p.multipliers.map(m => {
                  const c = costOf(p, m);
                  return `
                    <button type="button" id="tier-${p.id}-${m}" data-click="selectMultiplier" data-args='["${p.id}", ${m}]' aria-pressed="${mult === m}" class="px-3 py-1 rounded border text-sm ${mult === m ? 'bg-sky-600 text-white border-sky-600' : 'border-slate-500 text-slate-200'}">${c}</button>
                  `;
                }).join("")}
              </div>
            </div>
            ` : ""}
            ${summaryHtml(p, mult)}
            <div class="space-y-2 text-sm pt-3">
              ${odxCheckboxHtml()}
              <div class="bg-amber-900/40 border border-amber-700 rounded p-2 text-center">
                <p class="text-xs text-amber-200">REQUIRED MESSAGE</p>
                <p class="text-lg font-bold text-amber-300 font-mono">${p.message}</p>
              </div>
              ${(typeof odSimple === "function" && odSimple()) ? simplePayHtml(p, mult) : ""}
              <button ${(typeof odSimple === "function" && odSimple()) ? "hidden" : ""} data-click="sendPremium" data-args='["${p.id}"]' ${buyDisabled ? "disabled" : ""} class="w-full mt-2 ${buyDisabled ? 'bg-slate-600 text-slate-300 cursor-not-allowed opacity-60' : 'bg-sky-600 hover:bg-sky-500 text-white btn'} font-bold py-2 rounded">${buttonText}</button>
              ${(typeof odSimple === "function" && odSimple()) ? "" : (currentPlayerId ? ((typeof keylessSession !== "undefined" && keylessSession) ? `<p class="text-xs text-slate-400 text-center">Buying with player ID ${esc(currentPlayerId)} (Standard payouts). Validate your Custom API Key for Overdose X. Referrals need a Public or Custom API Key.</p>` : "") : `<p class="text-xs text-slate-400 text-center">Enter your Torn player ID or validate your Public or Custom API Key to buy a policy.</p>`)}
            </div>
          </div>`;

        return `
          <div class="card rounded-xl p-5 flex flex-col" data-policy="${p.id}" data-selected="${selected}" data-click="cardClick" data-args='["$event", "${p.id}"]' id="policy-card-${p.id}">
            <h3 class="text-xl font-bold text-sky-300">${p.name}</h3>
            ${p.tagline ? `<p class="mt-2"><span class="inline-block text-xs font-semibold px-2 py-0.5 rounded-full bg-sky-900/50 border border-sky-600 text-sky-200">${p.tagline}</span></p>` : ""}
            ${p.idealFor ? `<p class="text-xs text-slate-300 italic mt-1 mb-1">${p.idealFor}</p>` : ""}
            <dl class="text-xs bg-slate-800/50 rounded p-2 mt-2 mb-3 space-y-1">
              ${facts.map(([k, v]) => `<div class="flex justify-between gap-3"><dt class="text-slate-400 shrink-0">${k}</dt><dd class="text-slate-100 text-right">${v}</dd></div>`).join("")}
            </dl>
            ${selected ? "" : basePayoutHtml(p)}
            ${p.noLoyalty ? `<p class="text-xs text-slate-400 mb-2">Loyalty bonus does not apply.</p>` : ""}
            ${rulesNote}
            ${toggle}
            ${panel}
          </div>
        `;
      };

      // a selected card's group is shown open (unless the visitor collapsed it on purpose)
      const selSec = selectedPolicyId ? sectionOfPolicy(selectedPolicyId) : null;
      if (selSec && !userCollapsed.has(selSec)) openSections.add(selSec);
      if (selectedPolicyId && !buyPolicyUserCollapsed && typeof setBuyPolicyOpen === "function") setBuyPolicyOpen(true, false);

      container.innerHTML = STOREFRONT_SECTIONS.map(s => {
        const open = openSections.has(s.id);
        return `
        <section id="section-${s.id}" class="store-section" aria-labelledby="sec-${s.id}">
          <div class="store-section-head">
            <h2 id="sec-${s.id}" class="store-section-title">${s.title}</h2>
            <button type="button" id="toggle-${s.id}" class="store-section-toggle" data-click="toggleSection" data-args='["${s.id}"]' aria-expanded="${open}" aria-controls="body-${s.id}" aria-labelledby="sec-${s.id}">
              <svg class="store-section-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
            </button>
          </div>
          <div id="body-${s.id}" class="store-section-body"${open ? "" : " hidden"}>
            <div class="flex flex-wrap justify-center items-start gap-6">
              ${s.ids.map(id => renderCard(policies.find(p => p.id === id))).join("")}
            </div>
          </div>
        </section>
      `; }).join("");

      if (focusId) {  // a re-render replaces the buttons; put keyboard focus back where it was
        const el = document.getElementById(focusId);
        if (el && el.focus) el.focus();
      }
    }

    function chooseTier(id, mult) {
      selectedMultipliers[id] = mult;
      localStorage.setItem("selectedMultipliers", JSON.stringify(selectedMultipliers));
    }

    function selectMultiplier(id, mult) {
      chooseTier(id, mult);
      renderPolicies(`tier-${id}-${mult}`);
    }

    // t170u: open or close one policy-type group. Only the group's visibility changes: selection, tiers, prices and the
    // purchase flow are untouched. Updates the DOM in place (so the chevron animates) and remembers the state for re-renders.
    function setSectionOpen(secId, open, byUser) {
      if (!STOREFRONT_SECTIONS.some(x => x.id === secId)) return false;
      if (open) { openSections.add(secId); userCollapsed.delete(secId); }
      else { openSections.delete(secId); if (byUser !== false) userCollapsed.add(secId); }
      if (open && byUser !== false && typeof openCategoryOfferings === "function") openCategoryOfferings(secId);   // t405u
      const btn = document.getElementById("toggle-" + secId);
      const body = document.getElementById("body-" + secId);
      if (btn && btn.setAttribute) btn.setAttribute("aria-expanded", String(open));
      if (body) body.hidden = !open;
      return true;
    }
    function toggleSection(secId) { setSectionOpen(secId, !openSections.has(secId), true); }

    // t405u: choosing a policy category (its header/chevron or its Policy Types quick-nav pill) opens every offering in it,
    // as if Select had been pressed on each card. Cards opened earlier this way in other categories stay as they are.
    function openCategoryOfferings(secId) {
      const sec = STOREFRONT_SECTIONS.find(x => x.id === secId);
      if (!sec) return;
      sec.ids.forEach(id => {
        if (isCardOpen(id)) return;
        const p = policies.find(x => x.id === id);
        if (!p) return;
        categoryOpenIds.add(id);
        chooseTier(id, lowestTier(p));   // same as Select: a newly opened card starts at its lowest tier (1x)
      });
      renderPolicies();
    }

    // t171u: open or close the outer "Select Your Policy" section (visibility only; the groups inside keep their own state,
    // selection, tiers and prices are untouched).
    function setBuyPolicyOpen(open, byUser) {
      if (open) { buyPolicyOpen = true; buyPolicyUserCollapsed = false; }
      else { buyPolicyOpen = false; if (byUser !== false) buyPolicyUserCollapsed = true; }
      const btn = document.getElementById("toggle-buy-a-policy");
      const body = document.getElementById("buy-a-policy-body");
      if (btn && btn.setAttribute) btn.setAttribute("aria-expanded", String(buyPolicyOpen));
      if (body) body.hidden = !buyPolicyOpen;
    }
    function toggleBuyPolicy() { setBuyPolicyOpen(!buyPolicyOpen, true); }

    // Select / Close button (keyboard and screen readers): opens this card and closes any other; pressing it on the open card closes it.
    function togglePolicy(id) {
      if (isCardOpen(id)) {   // t405u: Close closes only this card
        if (selectedPolicyId === id) selectedPolicyId = null;
        categoryOpenIds.delete(id);
      } else {
        selectedPolicyId = id;
        const secId = sectionOfPolicy(id);
        if (secId) { openSections.add(secId); userCollapsed.delete(secId); }   // a selected card's group is always open
        if (typeof setBuyPolicyOpen === "function") setBuyPolicyOpen(true, false);   // t171u: and so is the outer "Select Your Policy" section
        const p = policies.find(x => x.id === id);
        chooseTier(id, lowestTier(p));   // a newly selected card always starts at its lowest tier (1x)
      }
      renderPolicies(`select-${id}`);
    }

    // Clicking / tapping anywhere on a closed card selects it (buttons and links inside keep their own action).
    function cardClick(ev, id) {
      if (isCardOpen(id)) return;   // t405u
      if (ev.target.closest && ev.target.closest("button, a, input, select, textarea")) return;
      togglePolicy(id);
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
      if (toggle) { toggle.textContent = `Sales: ${salesOpen ? "ON" : "OFF"}`; toggle.setAttribute("data-state", salesOpen ? "on" : "off"); }
      if (typeof odSyncSales === "function") odSyncSales();   // t289u: owner dashboard overview
      renderPolicies();
    }


    // t295u: Discord alerts switch and test button (owner only; the webhook URL is never sent to the browser)
    let discordAlerts = null;          // shared state for Overview and Settings & Help (t300u)
    let discordAlertsSeq = 0;          // ignores stale responses that arrive after a newer one
    function discordStateFrom(src) {
      // one normaliser for every source: summary.discord_alerts, the older summary.discord_notifications flag, or /api/admin/notify
      src = src || {};
      const a = src.discord_alerts && typeof src.discord_alerts === "object" ? src.discord_alerts : src;
      const hook = a.webhook_configured !== undefined ? !!a.webhook_configured : !!src.discord_notifications;
      const sw = a.alerts_enabled !== false;
      const ws = a.webhook_status === "invalid" || a.webhook_status === "not_set" || a.webhook_status === "configured"
        ? a.webhook_status : (hook ? "configured" : "not_set");   // t317u: not set vs set but invalid
      return { webhook_configured: hook, alerts_enabled: sw, alerts_active: hook && sw, webhook_status: ws,
               webhook_problem: typeof a.webhook_problem === "string" ? a.webhook_problem : "" };
    }
    function renderDiscordAlerts(st) {
      discordAlerts = discordStateFrom(st);
      st = discordAlerts;
      const hook = st.webhook_configured, sw = st.alerts_enabled, active = st.alerts_active;
      const label = !hook ? "NOT CONFIGURED" : (active ? "ON" : "OFF");   // t300u: same text in Overview and Settings
      const labelState = active ? "on" : "off";
      const setState = (id, text, state) => { const el = document.getElementById(id); if (el) { el.textContent = text; el.setAttribute("data-state", state); } };
      setState("od-notify-state", label, labelState);
      setState("od-notify-hook", hook ? "configured" : (st.webhook_status === "invalid" ? "set but not a Discord webhook URL" : "not set"), hook ? "on" : "off");
      setState("od-notify-switch", sw ? "ON" : "OFF", sw ? "on" : "off");
      setState("od-ov-notify-state", label, labelState);
      const oh = document.getElementById("od-ov-notify-hook");
      if (oh) oh.textContent = hook ? (sw ? "Webhook configured." : "Switched off; the webhook stays configured.")
        : (st.webhook_status === "invalid" ? "Webhook set but not a Discord webhook URL." : "Webhook not set on this server.");
      [["od-notify-toggle", sw ? "Turn alerts off" : "Turn alerts on"], ["od-ov-notify-btn", sw ? "Turn alerts off" : "Turn alerts on"]].forEach(([id, label]) => {
        const b = document.getElementById(id); if (b) { b.disabled = false; b.textContent = label; b.title = hook ? "" : "Set DISCORD_WEBHOOK_URL first"; }   // t316u: stays clickable so a click always explains
      });
      const tb = document.getElementById("od-notify-test"); if (tb) tb.disabled = false;   // t316u: never silently disabled
      const hint = document.getElementById("od-notify-hint"); if (hint) hint.hidden = hook;
    }
    async function refreshDiscordAlerts() {   // t300u: one source of truth, re-read on load and Refresh
      if (!adminToken) return;
      const seq = ++discordAlertsSeq;
      try {
        const st = await adminFetch("/api/admin/notify");
        if (seq !== discordAlertsSeq || !st || st.error || st.webhook_configured === undefined) return;
        renderDiscordAlerts(st);
      } catch (e) { /* keep the state from the dashboard payload */ }
    }
    function odOwnerHeaders() {   // t306u: the Discord controls use the same owner session token as the rest of the dashboard
      const h = { "Content-Type": "application/json" };
      if (adminToken) h["Authorization"] = `Bearer ${adminToken}`;
      return h;
    }
    function discordResult(text, kind) {   // t316u: one visible styled line under the Settings buttons and one under the Overview control
      const k = kind || (/^(Sent|Saved)/.test(text || "") ? "ok" : (/^(Sending|Saving)/.test(text || "") ? "busy" : (text ? "bad" : "")));
      ["od-notify-result", "od-ov-notify-msg"].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        el.hidden = false;
        el.textContent = text || "";
        el.setAttribute("data-kind", k);
      });
      const vis = ["od-notify-result", "od-ov-notify-msg"].map(id => document.getElementById(id)).find(el => el && el.offsetParent !== null && el.textContent);
      if (vis) { try { vis.scrollIntoView({ block: "nearest", behavior: "smooth" }); } catch (e) { vis.scrollIntoView(); } }
    }
    function discordErrText(e) { return (e && (e.message || e.name)) ? String(e.message || e.name) : String(e); }
    async function toggleDiscordAlerts() {
      try {
        if (discordAlerts && !discordAlerts.webhook_configured) {
          discordResult(discordAlerts.webhook_status === "invalid"
            ? "Alerts cannot be switched: the Discord webhook set on this server is not a Discord webhook URL" + (discordAlerts.webhook_problem ? " (" + discordAlerts.webhook_problem + ")" : "") + ". In Railway → od-insurance service → Variables, check DISCORD_WEBHOOK_URL, then apply/deploy."
            : "Alerts cannot be switched: no Discord webhook is set on this server. In Railway → od-insurance service → Variables, add DISCORD_WEBHOOK_URL, then apply/deploy.", "bad");
          return;
        }
        const sw = !discordAlerts || discordAlerts.alerts_enabled !== false;
        if (sw && !confirm("Turn Discord alerts OFF? No alert messages will be sent until you turn them on again. The webhook stays configured.")) return;
        discordResult("Saving…", "busy");
        const res = await fetch(`${API_BASE}/api/admin/notify`, { method: "POST", headers: odOwnerHeaders(),   // t306u: owner session token
          body: JSON.stringify({ enabled: !sw }) });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) { discordResult("Not saved: owner session expired. Validate your API key again.", "bad"); return; }
        if (res.status === 403) { discordResult("Not saved: " + (data.error || "only the owner can change Discord alerts."), "bad"); return; }
        if (!data.success) { discordResult("Failed (HTTP " + res.status + "): " + (data.error || data.message || "Unknown error"), "bad"); return; }
        discordAlertsSeq++;
        renderDiscordAlerts(data);
        if (data.changed === false) discordResult("No change: alerts were already " + (sw ? "on" : "off") + ".", "ok");
        else discordResult("Saved: alerts are now " + (data.alerts_enabled === false ? "OFF" : "ON") + "." + (data.notice_sent === false ? " The Discord on/off message could not be sent." : ""), data.notice_sent === false ? "bad" : "ok");
      } catch (e) { discordResult("Could not reach the server: " + discordErrText(e), "bad"); }
    }
    async function sendDiscordTest() {
      const tb = document.getElementById("od-notify-test");
      try {
        discordResult("Sending…", "busy");
        if (tb) tb.disabled = false;
        const res = await fetch(`${API_BASE}/api/admin/notify/test`, { method: "POST", headers: odOwnerHeaders(),   // t306u: owner session token
          body: JSON.stringify({}) });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) { discordResult("Not sent: owner session expired. Validate your API key again.", "bad"); }
        else if (res.status === 403) { discordResult("Not sent: " + (data.error || "only the owner can send a test message."), "bad"); }
        else if (res.status === 429) { discordResult(data.message || "Too many test messages. Please wait a minute and try again.", "bad"); }
        else if (data.result === "not_configured") { discordResult(data.message || "Not configured: set DISCORD_WEBHOOK_URL (or discord_webhook.txt).", "bad"); }
        else if (data.success) { discordResult(data.message || "Sent", "ok"); }
        else discordResult(data.message || data.error || ("Failed (HTTP " + res.status + ")"), "bad");
      } catch (e) { discordResult("Could not reach the server: " + discordErrText(e), "bad"); }
      if (tb) tb.disabled = false;
    }

    // ---------------------------------------------------------------- t337u: daily jobs (reserve warning, automatic backup, daily summary)
    let dailyState = null;
    function odTct(ts) { return fmtCentral(ts, "never"); }   // t391u: Owner Dashboard settings/backup/summary times in US Central
    function odNum(n) { return n === null || n === undefined ? "?" : Number(n).toLocaleString("en-US"); }
    function dailyResult(text, kind) {
      const el = document.getElementById("od-daily-result");
      if (!el) return;
      el.hidden = !text;
      el.textContent = text || "";
      el.setAttribute("data-kind", kind || "");
    }
    function setOnOff(id, on) {
      const el = document.getElementById(id);
      if (el) { el.textContent = on ? "ON" : "OFF"; el.setAttribute("data-state", on ? "on" : "off"); }
    }
    function renderDaily(d) {
      if (!d || !d.settings) return;
      dailyState = d;
      const s = d.settings, r = d.reserve || {}, b = d.backup || {}, sm = d.summary || {};
      const rs = document.getElementById("od-reserve-status");
      if (rs) {
        let t = r.xanax === null || r.xanax === undefined ? "Reserve: unknown" : ("Reserve: " + odNum(r.xanax) + " Xanax (" + r.source_label + (r.source === "inventory" ? ", read " + odTct(r.as_of) : "") + ")");
        t += " · threshold " + odNum(s.reserve_threshold) + " Xanax · " + (r.below === null || r.below === undefined ? "no reading" : (r.below ? "BELOW by " + odNum(-r.gap) : "OK"));
        if (r.inventory && r.inventory.error && r.source !== "inventory") t += " · Torn inventory not read: " + r.inventory.error;
        rs.textContent = t;
        rs.setAttribute("data-below", r.below ? "1" : "0");
      }
      const th = document.getElementById("od-reserve-threshold"); if (th && document.activeElement !== th) th.value = s.reserve_threshold;
      const src = document.getElementById("od-reserve-source"); if (src) src.value = s.reserve_source;
      const mc = document.getElementById("od-reserve-manual"); if (mc && document.activeElement !== mc) mc.value = s.reserve_manual_count === null ? "" : s.reserve_manual_count;
      setOnOff("od-reserve-alerts", s.reserve_alerts_enabled);
      setOnOff("od-backup-enabled", s.backup_auto_enabled);
      setOnOff("od-summary-enabled", s.summary_enabled);
      setOnOff("od-simple-enabled", s.simple_mode);   // t345u
      const bt = document.getElementById("od-backup-time"); if (bt && document.activeElement !== bt) bt.value = s.backup_time;
      const st = document.getElementById("od-summary-time"); if (st && document.activeElement !== st) st.value = s.summary_time;
      const bs = document.getElementById("od-backup-status");
      if (bs) bs.textContent = b.last_status === "failed" ? ("Last backup: FAILED " + odTct(b.last_failed_at) + " (" + (b.last_error || "unknown error") + ")" + (b.last_ok_at ? "; last good one " + odTct(b.last_ok_at) : ""))
        : (b.last_ok_at ? ("Last backup: ok " + odTct(b.last_ok_at) + " (" + (b.last_how || "manual") + (b.last_file ? ", " + b.last_file : "") + ")") : "Last backup: none yet");
      const ss = document.getElementById("od-summary-status");
      if (ss) ss.textContent = "Daily summary: last sent " + odTct(sm.last_sent_at) + (d.discord && d.discord.alerts_active === false ? " · Discord alerts are off or not configured, so nothing is posted" : "");
    }
    async function loadDaily() {
      if (!adminToken) return;
      try {
        const res = await fetch(`${API_BASE}/api/admin/daily`, { headers: odOwnerHeaders() });
        const d = await res.json().catch(() => ({}));
        if (res.ok) renderDaily(d);
      } catch (e) { /* the card keeps its last state */ }
    }
    async function dailyPost(path, body) {
      const res = await fetch(`${API_BASE}${path}`, { method: "POST", headers: odOwnerHeaders(), body: JSON.stringify(body) });
      const d = await res.json().catch(() => ({}));
      if (res.status === 401) return { ok: false, msg: "Owner session expired. Validate your API key again." };
      if (d && d.settings) renderDaily(d);
      return { ok: res.ok && d.success !== false, msg: d.message || d.error || ("HTTP " + res.status), d };
    }
    async function dailySave(key) {
      const ids = { reserve_threshold: "od-reserve-threshold", reserve_manual_count: "od-reserve-manual", reserve_source: "od-reserve-source", backup_time: "od-backup-time", summary_time: "od-summary-time" };
      const el = document.getElementById(ids[key]);
      if (!el) return;
      let v = String(el.value || "").trim();
      if (key === "reserve_manual_count" && v === "") v = "clear";
      dailyResult("Saving…", "busy");
      try {
        const r = await dailyPost("/api/admin/daily/settings", { [key]: v });
        dailyResult(r.ok ? "Saved." : "Not saved: " + r.msg, r.ok ? "ok" : "bad");
      } catch (e) { dailyResult("Could not reach the server.", "bad"); }
    }
    async function dailyToggle(key) {
      const cur = dailyState && dailyState.settings ? dailyState.settings[key] : true;
      dailyResult("Saving…", "busy");
      try {
        const r = await dailyPost("/api/admin/daily/settings", { [key]: !cur });
        if (r.ok && key === "simple_mode" && r.d && r.d.settings) {
          document.documentElement.classList.toggle("od-simple", !!r.d.settings.simple_mode);
          renderPolicies();
        }
        dailyResult(r.ok ? "Saved: " + (r.d.settings[key] ? "ON" : "OFF") + "." : "Not saved: " + r.msg, r.ok ? "ok" : "bad");
      } catch (e) { dailyResult("Could not reach the server.", "bad"); }
    }
    async function dailyRun(job) {
      const pre = document.getElementById("od-summary-preview");
      dailyResult(job === "backup" ? "Backing up…" : (job === "reserve" ? "Reading Torn inventory…" : (job === "summary" ? "Sending…" : "Loading…")), "busy");
      try {
        const r = await dailyPost("/api/admin/daily/run", { job });
        if (job === "preview") {
          if (pre) { pre.textContent = (r.d && r.d.text) || ""; pre.hidden = !(r.d && r.d.text); }
          dailyResult(r.ok ? "Preview below (not sent)." : r.msg, r.ok ? "ok" : "bad");
          return;
        }
        dailyResult(r.msg, r.ok ? "ok" : "bad");
      } catch (e) { dailyResult("Could not reach the server.", "bad"); }
    }

    async function toggleSales() {
      if (!confirm(salesOpen ? "Pause new policy sales? Existing policies, payment checks and claims keep working." : "Resume new policy sales?")) return;   // t289u
      try {
        const res = await fetch(`${API_BASE}/api/admin/sales`, {
          method: "POST",
          headers: Object.assign({ "Content-Type": "application/json" }, adminToken ? { "Authorization": `Bearer ${adminToken}` } : {}),   // t316u: owner session token, like the Discord controls
          body: JSON.stringify({ api_key: currentApiKey, sales_open: !salesOpen })
        });
        const data = await res.json();
        if (!data.success) alert("Failed: " + (res.status === 401 ? "Owner session expired. Validate your API key again." : (data.error || "Unknown error")));
      } catch (e) {
        alert("Could not reach the server.");
      }
      loadSalesStatus();
    }

    // Both API key boxes (header, above Claim Bot) share one page session.
    const API_KEY_INPUT_IDS = ["api-key", "api-key-claimbot"];
    function syncApiKeyInputs(source) {
      API_KEY_INPUT_IDS.forEach(id => {
        const el = document.getElementById(id);
        if (el && el !== source && el.value !== source.value) el.value = source.value;
      });
    }
    function bindApiKeySync() {
      API_KEY_INPUT_IDS.forEach(id => {
        const el = document.getElementById(id);
        if (el && !el.dataset.syncBound) {
          el.dataset.syncBound = "1";
          el.addEventListener("input", () => syncApiKeyInputs(el));
        }
      });
    }
    // t156u: account status indicator in #customer-status (above the loyalty line). Hidden until a successful validation.
    function showAccountStatus(name, playerId, odx) {
      const box = document.getElementById("account-status");
      if (!box) return;
      const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      set("account-status-name", `${name ?? ""} [${playerId}]`);
      set("account-status-odx", odx ? "Eligible" : "Not eligible");
      const badge = document.getElementById("account-status-odx");
      const wrap = badge && badge.parentElement;
      if (wrap && wrap.classList) {
        const on = ["border-orange-500", "bg-orange-900/50", "text-orange-300"], off = ["border-slate-600", "bg-slate-800/60", "text-slate-300"];
        wrap.classList.remove(...on, ...off);
        wrap.classList.add(...(odx ? on : off));
      }
      set("account-status-tier", "Checking\u2026");
      if (box.classList) box.classList.remove("hidden");
    }
    // t273u: show which kind of key was validated. kind: "public" | "custom" | null (player ID only / hidden)
    function setAccountStatusKey(kind) {
      const el = document.getElementById("account-status-key");
      if (!el) return;
      el.textContent = kind === "public" ? "Public API Key verified. Overdose X requires a Custom API Key."
        : kind === "custom" ? "Custom API Key verified." : "";
      if (el.classList) el.classList.toggle("hidden", !kind);
    }
    function hideAccountStatus() {
      const box = document.getElementById("account-status");
      if (box && box.classList) box.classList.add("hidden");
      if (typeof setAccountStatusKey === "function") setAccountStatusKey(null);
      // t180u: the referral section stays visible for everyone; a failed validation / cleared key only returns it to the public state
      if (typeof showReferralPublicState === "function") showReferralPublicState();
    }
    function setAccountStatusTier(tier) {
      const el = document.getElementById("account-status-tier");
      if (!el) return;
      if (!tier) { el.textContent = "Unavailable"; return; }
      const d = typeof LOYALTY_TIER_DEFS === "object" ? LOYALTY_TIER_DEFS[tier] : null;
      if (!d) { el.textContent = tier; return; }   // unknown tier: name only
      el.textContent = "";
      el.appendChild(yellowSpan(`${tier} - ${d}`));   // t167u: "Base - No Bonus", yellow
    }

    // t222u: Overdose X source for the signed-in key. odxMode: "detected" (perk read from the key: ticked + locked), "none" (key can read
    // perks but shows none: unticked + locked) or "declare" (Public key, or a key that cannot show perks: the buyer decides).
    let odxMode = null;
    let odxDeclared = false;
    function odxModeFrom(data) {
      // t273u: a Public API Key can never declare Overdose X (Custom only): Standard payouts, box locked.
      if (data.key_kind === "public" || data.key_access === "public") return "public";
      if (data.odx_auto_detect === false) return "declare";            // Custom key without perks / perks read skipped
      return data.has_overdose_x ? "detected" : "none";               // perks were read (or an older response without the field)
    }
    function setOdxDeclared(v) {
      odxDeclared = odxMode === "declare" && !!v;   // t273u: never from a Public API Key (odxMode "public")
      refreshOdxBadge();
    }
    function refreshOdxBadge() {
      const el = document.getElementById("account-status-odx");
      if (!el || odxMode === null) return;
      el.textContent = odxMode === "detected" ? "Eligible" : (odxMode === "none" || odxMode === "public") ? "Not eligible" : (odxDeclared ? "Declared" : "Not checked");
      const wrap = el.parentElement;
      if (wrap && wrap.classList) {
        const on = ["border-orange-500", "bg-orange-900/50", "text-orange-300"], off = ["border-slate-600", "bg-slate-800/60", "text-slate-300"];
        const isOn = odxMode === "detected" || (odxMode === "declare" && odxDeclared);
        wrap.classList.remove(...on, ...off);
        wrap.classList.add(...(isOn ? on : off));
      }
    }
    // t258u: keyless identification. The player ID is checked by the server when the policy is registered.
    function usePlayerId() {
      const inp = document.getElementById("player-id-input");
      const raw = String(inp && inp.value || "").trim();
      if (!/^\d{1,10}$/.test(raw) || parseInt(raw, 10) <= 0) { alert("Please enter your Torn player ID (numbers only)."); return; }
      currentPlayerId = parseInt(raw, 10);
      currentApiKey = null;
      keylessSession = true;
      renderPolicyReminders([]); updateTestimonialForm([]);   // t339u: policy history (and its reminders) needs a validated key
      hasOdx = false;
      odxMode = null;
      odxDeclared = false;
      showAccountStatus("Player", currentPlayerId, false);
      setAccountStatusKey(null);
      const odxEl = document.getElementById("account-status-odx"); if (odxEl) odxEl.textContent = "Not checked (no key)";
      // t281u: no loyalty tier for a player-ID-only session
      const tierPill = document.getElementById("account-status-tier");
      if (tierPill && tierPill.parentElement && tierPill.parentElement.classList) tierPill.parentElement.classList.add("hidden");
      document.getElementById("owner-controls").classList.add("hidden");
      hideDashboard();
      renderPolicies();
      loadSalesStatus();
      const h = document.getElementById("policy-history");
      if (h) h.innerHTML = `<p class="text-slate-400">Validate your Public or Custom API Key to load history.</p>`;
      renderPolicyReminders([]); updateTestimonialForm([]);   // t339u
      fillClaimPolicies([]);
      loadLoyalty();
    }

    async function validateApi(inputId) {
      const source = (typeof inputId === "string" && document.getElementById(inputId)) || document.getElementById("api-key");
      if (source) syncApiKeyInputs(source);
      const key = source?.value?.trim();
      if (!key || key.length < 10) {
        alert("Please enter a valid Public or Custom API Key.");
        hideAccountStatus();
        return;
      }
      try {
        // Checked by our server: it reads the key's access level from Torn (v2 key/info). Public keys are accepted (t222u).
        const res = await fetch(`${API_BASE}/api/validate-key`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify((() => { const refCode = typeof pendingReferralCode === "function" ? pendingReferralCode() : null; return refCode ? { api_key: key, ref: refCode } : { api_key: key }; })())
        });
        const data = await res.json();
        if (!data.success) {
          const msg = data.error || "Unknown error";
          alert(res.ok || msg.includes("Minimal API key") || msg.includes("Public API key") || msg.includes("Custom API Key") || msg.includes("access level") || msg.includes("Overdose X") ? msg : "Invalid API Key: " + msg);
          hideAccountStatus();
          return;
        }
        currentPlayerId = data.player_id;
        currentApiKey = key;
        keylessSession = false;
        hasOdx = !!data.has_overdose_x;
        odxMode = odxModeFrom(data);
        odxDeclared = false;
        // t156u: on-page account status indicator instead of the validation success alert
        showAccountStatus(data.name, currentPlayerId, hasOdx);
        { const tp = document.getElementById("account-status-tier"); if (tp && tp.parentElement && tp.parentElement.classList) tp.parentElement.classList.remove("hidden"); }   // t281u
        setAccountStatusKey(data.key_kind || (data.key_access === "public" ? "public" : "custom"));   // t273u
        refreshOdxBadge();
        document.getElementById("owner-controls").classList.toggle("hidden", currentPlayerId !== 4504627);
        if (currentPlayerId === 4504627) ownerLogin(); else hideDashboard();
        renderPolicies();
        loadSalesStatus();
        loadHistory();
        loadLoyalty();
        if (data.referral && typeof handleReferralResult === "function") handleReferralResult(data.referral);
        if (typeof loadReferrals === "function") loadReferrals();
      } catch (e) {
        alert("API validation failed. Check your Public or Custom API Key and connection.");
        hideAccountStatus();
      }
    }

    async function loadHistory() {
      if (!currentPlayerId || (typeof keylessSession !== "undefined" && keylessSession)) { renderPolicyReminders([]); updateTestimonialForm([]); return; }
      const el = document.getElementById("policy-history");
      try {
        // t198u: the server requires the validated key (POST body, never the URL) to return this player's policies.
        const res = await fetch(`${API_BASE}/api/history/${currentPlayerId}`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: currentApiKey })
        });
        if (res.ok === false) {
          el.innerHTML = `<p class="text-amber-300">Could not load your policy history. Validate your Public or Custom API Key and try again.</p>`;
          return;
        }
        const history = await res.json();
        renderPolicyReminders(history);   // t339u
        updateTestimonialForm(history);   // t340u
        if (!history || history.length === 0) {
          el.innerHTML = `<p class="text-slate-400">No policies found.</p>`;
          fillClaimPolicies([]);
          return;
        }
        fillClaimPolicies(history);
        let rows = history.map(p => `
          <tr class="border-b border-slate-700">
            <td class="py-2">${esc(policyDisplayName(p.policy_type))}${doseLine(p)}</td>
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


    // ---- t339u: renewal reminders + one-click Renew -------------------------------------------------------------------
    // The server marks history rows that expire soon (last 24h, or the last quarter of a shorter policy) or expired in the
    // last 48h. Renew is a normal purchase: it selects the same card and coverage (multiplier) at today's price and runs
    // sendPremium, so /api/register applies every rule (sales pause, policy limits, Overdose X, unpaid 24h sunset).
    let policyReminderRows = [];
    let renewInFlight = false;
    function policyReminderText(p) {
      if (p.renewal_pending) return "Renewal awaiting payment.";
      if (p.reminder === "expiring") return `Expires in ${formatTimeLeft(p.end_time)} (ends ${fmtTime(p.end_time)}).`;
      return `Expired on ${fmtTime(p.end_time)}.`;
    }
    function renderPolicyReminders(history) {
      const box = document.getElementById("policy-reminders");
      policyReminderRows = (Array.isArray(history) ? history : []).filter(p => p && (p.reminder === "expiring" || p.reminder === "expired"));
      if (!box) return;
      if (!policyReminderRows.length) { box.innerHTML = ""; if (box.classList) box.classList.add("hidden"); return; }
      const rows = policyReminderRows.map(p => {
        const sold = !!policies.find(x => x.id === p.policy_type);
        const button = p.renewable && sold
          ? `<button type="button" class="od-btn od-btn-warn od-btn-xs" data-renew="${Number(p.id)}" data-click="renewPolicy" data-args='[${Number(p.id)}]'>Renew</button>`
          : "";
        const extra = !p.renewal_pending && !(p.renewable && sold)
          ? `<p class="text-xs text-slate-400">No longer sold. Choose a new policy in Select Your Policy.</p>`
          : "";
        return `
          <div class="mt-2 flex flex-wrap items-center justify-between gap-2 bg-slate-800/50 rounded p-3" data-reminder="${esc(p.reminder)}">
            <div class="text-left">
              <p class="font-semibold text-white">${esc(policyDisplayName(p.policy_type))} (ID ${Number(p.id)})</p>
              <p class="text-sm ${p.reminder === "expiring" ? "text-amber-300" : "text-slate-300"}">${esc(policyReminderText(p))}</p>
              ${extra}
            </div>
            ${button}
          </div>`;
      }).join("");
      box.innerHTML = `
        <p class="text-sm font-semibold text-amber-300">Renewal reminder</p>
        ${rows}
        <p class="text-xs text-slate-400 mt-2">Renew starts a new purchase of the same policy at today's price. If the old policy is still active, the new one replaces it when your payment is received.</p>`;
      if (box.classList) box.classList.remove("hidden");
    }
    async function renewPolicy(policyId) {
      if (renewInFlight) return;
      const old = policyReminderRows.find(x => Number(x.id) === Number(policyId));
      const p = old ? policies.find(x => x.id === old.policy_type) : null;
      if (!old || !old.renewable || !p) return;
      // Same coverage as before if the card still offers it (else the card's lowest tier); the price is today's.
      const mult = p.multipliers.includes(Number(old.multiplier)) ? Number(old.multiplier) : (typeof lowestTier === "function" ? lowestTier(p) : 1);
      selectedPolicyId = p.id;
      const secId = sectionOfPolicy(p.id);
      if (secId) { openSections.add(secId); userCollapsed.delete(secId); }
      setBuyPolicyOpen(true, false);
      chooseTier(p.id, mult);
      renderPolicies();
      renewInFlight = true;
      try { await sendPremium(p.id); } finally { renewInFlight = false; }
    }

    // Dose-capped policies (30-Day Monthly Flex; Weekly / Catastrophic Stack sold since the hard cap): live dose count from the server (dose_cap / doses_used / doses_remaining / end_reason).
    function doseLine(p) {
      let out = "";
      if (p.dose_cap) {
        const left = p.doses_remaining == null ? "—" : p.doses_remaining;
        out += `<div class="text-xs text-sky-200">Doses remaining: ${left} / ${p.dose_cap}</div>`;
      }
      if (p.end_reason === "dose_cap") out += `<div class="text-xs text-amber-300">Coverage ended: dose cap reached</div>`;
      return out;
    }

    function fillClaimPolicies(history) {
      const select = document.getElementById("claim-policy");
      const previous = select.value;
      const active = (Array.isArray(history) ? history : []).filter(p => (p.claimable ?? p.active) === 1);
      select.innerHTML = active.length
        ? active.map(p => `<option value="${p.id}">${esc(policyDisplayName(p.policy_type))} (ID ${p.id}) - claims ${p.claims_used ?? 0} / ${p.max_claims}, ${p.active === 1 ? formatTimeLeft(p.end_time) + " left" : "coverage ended"}</option>`).join("")
        : `<option value="">No active policies</option>`;
      if (active.some(p => String(p.id) === previous)) select.value = previous;
    }

    // Loyalty status line, shown on two lines: `head` ("Your Loyalty Bonus: <Tier> tier.") then a <br> then `rest`.
    // Text is set with textContent only, so API data is never parsed as HTML.
    function setLoyaltyLines(head, rest) {
      const el = document.getElementById("loyalty-text");
      if (!el) return;
      const h = document.createElement("span"); h.id = "loyalty-head";
      fillTierText(h, head, /(?<=^Your Loyalty Bonus: ).+ tier(?: - .+)?(?=\.$)/);   // "Base tier - No Bonus" / "Silver tier - +1 Xanax per claim" / ...
      const b = document.createElement("span"); b.id = "loyalty-body";
      fillTierText(b, rest, /(?<=gets you to )[A-Z][A-Za-z]*(?= \(|\.)/);   // line 2: the next tier name, "... gets you to Silver (+1 Xanax per claim)."
      el.replaceChildren(h, document.createElement("br"), b);
    }

    // t166u / t167u: the tier name ("Base", "Silver", "Gold", ...) is followed by its definition, e.g. "Base tier - No Bonus".
    // The tier name AND its definition sit in one yellow span (text-yellow-400); the rest of the line keeps the line's orange.
    // Definitions come from the loyalty API's `tiers` list (name + bonus_xanax, the backend's own rules); until it has loaded,
    // LOYALTY_TIER_DEFS (kept identical to app.py's LOYALTY_TIERS / LOYALTY_BASE_NAME by a test) is used.
    // Text is set with textContent only, so API data is never parsed as HTML.
    var LOYALTY_TIER_SPAN_CLASS = "text-yellow-400";
    var LOYALTY_TIER_DEFS = { Base: "No Bonus", Silver: "+1 Xanax per claim", Gold: "+2 Xanax per claim" };
    function setLoyaltyTierDefs(tiers) {
      const m = {};
      (Array.isArray(tiers) ? tiers : []).forEach(t => {
        if (t && typeof t.name === "string" && t.name && Number.isFinite(Number(t.bonus_xanax))) {
          const b = Number(t.bonus_xanax);
          m[t.name] = b > 0 ? `+${b} Xanax per claim` : "No Bonus";
        }
      });
      if (Object.keys(m).length) LOYALTY_TIER_DEFS = m;
    }
    function tierLabel(name) {
      const d = LOYALTY_TIER_DEFS[name];
      return d ? `${name} tier - ${d}` : `${name} tier`;
    }
    // Wraps `text` in yellow. If `anchor` is given, the text starts after that phrase.
    function yellowSpan(text) {
      const t = document.createElement("span");
      t.className = LOYALTY_TIER_SPAN_CLASS;
      t.setAttribute("data-loyalty-tier", "");
      t.textContent = text;
      return t;
    }
    function fillTierText(span, text, re) {
      const m = re.exec(text);
      if (!m) { span.textContent = text; return; }
      span.textContent = "";
      span.appendChild(document.createTextNode(text.slice(0, m.index)));
      span.appendChild(yellowSpan(m[0]));
      span.appendChild(document.createTextNode(text.slice(m.index + m[0].length)));
    }
    async function loadLoyalty() {
      if (!currentPlayerId) return;
      // t281u: loyalty status is only shown with a validated Public or Custom API Key. A player-ID-only session
      // does not call the server and keeps the default text.
      if (typeof keylessSession !== "undefined" && keylessSession) {
        setLoyaltyLines("Your Loyalty Bonus:", "Validate your Public or Custom API Key to check your status.");
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/api/loyalty/${currentPlayerId}`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: currentApiKey })
        });
        if (res.ok === false) throw new Error("loyalty " + res.status);
        const data = await res.json();
        const earned = data.qualifying_premium_90d || 0;
        const tier = data.tier || "Base";
        setLoyaltyTierDefs(data.tiers);
        if (typeof setAccountStatusTier === "function") setAccountStatusTier(tier);   // t156u: same tier source as the loyalty line
        // Bonus per claim of each tier, from the API's tier list (fallback: Silver +1, Gold +2).
        const tierBonus = { Silver: 1, Gold: 2 };
        (Array.isArray(data.tiers) ? data.tiers : []).forEach(t => { if (t && t.name) tierBonus[t.name] = t.bonus_xanax || 0; });
        const head = `Your Loyalty Bonus: ${tier} tier.`;
        let line = `You have ${earned} Xanax of qualifying premium from the last 90 days, so `;
        line += data.bonus_xanax > 0 ? `you get +${data.bonus_xanax} Xanax per claim.` : "no bonus yet.";
        if (data.next_tier) {
          const nb = tierBonus[data.next_tier];
          line += ` Spending ${data.next_tier_needs - earned} more Xanax gets you to ${data.next_tier}` + (nb > 0 ? ` (+${nb} Xanax per claim).` : ".");
        } else if (tier !== "Base") {
          line += " You're at the top tier.";
        }
        setLoyaltyLines(`Your Loyalty Bonus: ${tierLabel(tier)}.`, line);
      } catch (e) {
        setLoyaltyLines("Your Loyalty Bonus:", "Could not load your loyalty status. Validate your Public or Custom API Key to check your status.");
        if (typeof setAccountStatusTier === "function") setAccountStatusTier(null);
      }
    }

    async function sendPremium(policyId) {
      if (!currentPlayerId) {
        alert("Enter your Torn player ID or validate your Public or Custom API Key to buy a policy.");
        return;
      }
      if (!salesOpen && currentPlayerId !== 4504627) {
        alert(salesMessage || SALES_PAUSED_DEFAULT);
        return;
      }
      const p = policies.find(x => x.id === policyId);
      const mult = multOf(p);
      const cost = costOf(p, mult);
      let registered = null;   // t153u: the /api/register response (policy, premium, required message, recipient)

      // Temporary test purchase for your account only (instantly active). t164u: Cancel aborts the whole purchase (no
      // registration, no policy row, no payment panel); it used to fall through and register a real pending policy.
      let testMode = false;
      if (currentPlayerId === 4504627) {
        if (!confirm(`TEST MODE: Create ${p.name} policy for yourself?`)) return;
        testMode = true;
      }

      // Everyone: register the policy as pending; it activates when the Xanax is received.
      try {
        const res = await fetch(`${API_BASE}/api/register`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            player_id: currentPlayerId,
            message: p.message,
            xanax_sent: cost,
            api_key: (typeof keylessSession !== "undefined" && keylessSession) ? undefined : currentApiKey,
            policy_type: p.id,
            premium: cost,
            duration_hours: getDurationHours(p),
            max_claims: p.maxClaims || 0,
            has_overdose_x: hasOdx,
            odx_declared: typeof odxMode !== "undefined" && odxMode === "declare" && odxDeclared,
            test_mode: testMode
          })
        });
        const result = await res.json();
        registered = result;
        if (!result.success) {
          const rmsg = result.error || "Unknown error";
          alert(rmsg.includes("Minimal API key") || rmsg.includes("Public API key") || rmsg.includes("Custom API Key") || rmsg.includes("access level") || rmsg.includes("Overdose X") ? rmsg : "Failed: " + rmsg);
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

      // t153u: on-page payment panel instead of the payment-instruction alert (and instead of auto-opening Torn's inventory;
      // the panel's "Open Torn inventory" link is only a link). Values come from the registration response, with the
      // values sent at registration as a fallback.
      const r = registered || {};
      showPaymentPanel({
        name: typeof policyDisplayName === "function" ? policyDisplayName(r.policy_type || p.id) : p.name,   // p.name is the same display name
        mult,
        recipient: r.send_to || "OompaX [4504627]",
        amount: r.premium_xanax ?? cost,
        message: r.required_message || p.message,
        policyId: r.policy_id
      });
    }

    // t153u: coverage label from the purchased tier multiplier (no existing tier names on the page; the tier buttons show the cost).
    const COVERAGE_LABELS = { 1: "Single Coverage", 2: "Double Coverage", 3: "Triple Coverage", 4: "Quadruple Coverage" };
    function coverageLabel(mult) { return COVERAGE_LABELS[mult] || `${mult}x Coverage`; }
    let paymentPanelData = null;
    function showPaymentPanel(info) {
      const panel = document.getElementById("payment-panel");
      if (!panel) return;
      paymentPanelData = info;
      const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      set("payment-policy", `${info.name} \u2014 ${coverageLabel(info.mult)}`);
      set("payment-recipient", info.recipient);
      set("payment-amount", String(info.amount));
      set("payment-message", info.message);
      set("payment-status", "Awaiting payment");
      set("payment-policy-id", info.policyId ? `Policy ID: ${info.policyId} (keep it for a manual claim)` : "");   // t258u
      ["recipient", "amount", "message"].forEach(k => { const b = document.getElementById("payment-copy-" + k); if (b) b.textContent = "Copy"; });
      if (panel.classList) panel.classList.remove("hidden");
      if (typeof panel.scrollIntoView === "function") panel.scrollIntoView({ block: "start" });
    }
    function closePaymentPanel() {
      const panel = document.getElementById("payment-panel");
      if (panel && panel.classList) panel.classList.add("hidden");
    }

    (() => {  // t153u: payment panel controls
      const on = (id, fn) => { const el = document.getElementById(id); if (el && typeof el.addEventListener === "function") el.addEventListener("click", fn); };
      on("payment-panel-close", closePaymentPanel);
      on("payment-copy-recipient", ev => copyText(paymentPanelData ? paymentPanelData.recipient : "", ev, ev.currentTarget));
      on("payment-copy-amount", ev => copyText(paymentPanelData ? String(paymentPanelData.amount) : "", ev, ev.currentTarget));
      on("payment-copy-message", ev => copyText(paymentPanelData ? paymentPanelData.message : "", ev, ev.currentTarget));
      const panel = document.getElementById("payment-panel");
      if (panel && typeof panel.addEventListener === "function") panel.addEventListener("click", ev => { if (ev.target === panel) closePaymentPanel(); });
      if (typeof document.addEventListener === "function") document.addEventListener("keydown", ev => { if (ev.key === "Escape") closePaymentPanel(); });
    })();

    document.getElementById("submit-claim").addEventListener("click", async () => {
      // No validated key: the paste alone is sent; the server ties it to a policy or queues it for review.
      const keyed = !!currentApiKey && !!currentPlayerId && !(typeof keylessSession !== "undefined" && keylessSession);
      const log = document.getElementById("claim-log").value.trim();
      if (!log) {
        alert("Please paste your overdose event from your Events page.");
        return;
      }
      const msgEl = document.getElementById("claim-message");
      const policyId = keyed ? document.getElementById("claim-policy").value : "";
      if (keyed && !policyId) {
        msgEl.textContent = "Please select an active policy.";
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/api/claim/manual`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(keyed ? { api_key: currentApiKey, policy_id: parseInt(policyId, 10), event_text: log } : { event_text: log })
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
    let showClosedUnmatched = false;   // t247u: "Show closed" on the Unmatched payments table
    let showClosedForwards = false;    // OIB-138: "Show closed" on the Forwarded events table
    let forwardsClosedRows = null;

    function esc(v) {
      return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
    // t422u: Torn date format DD/MM/YY everywhere a timestamp is displayed.
    const tornDate = iso => iso.slice(8, 10) + "/" + iso.slice(5, 7) + "/" + iso.slice(2, 4);   // "2026-12-20" -> "20/12/26"
    function fmtTime(ts) { return ts ? tornDate(new Date(ts * 1000).toISOString()) + new Date(ts * 1000).toISOString().slice(10, 16).replace("T", " ") + " TCT" : "—"; }
    // t391u: Owner Dashboard times were US Central only. t422u: every Owner Dashboard timestamp now shows the Torn date +
    // TCT first, then US Central (America/Chicago, CST/CDT automatically), 24-hour. Display only; stored Unix timestamps unchanged.
    const OWNER_TIME_COLS = new Set(["created_at", "paid_at", "end_time", "od_time", "event_time", "resolved_at", "refunded_at", "expires_at", "detected_at", "registered_at", "first_paid_at"]);
    function fmtCentral(ts, fallback) {
      if (!ts) return fallback === undefined ? "—" : fallback;
      const tct = fmtTime(ts);
      try {
        const parts = new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", year: "numeric", month: "2-digit",
          day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short" }).formatToParts(new Date(ts * 1000));
        const g = t => (parts.find(p => p.type === t) || {}).value || "";
        const cdate = g("day") + "/" + g("month") + "/" + g("year").slice(-2);
        // The Central date is added only when it differs from the TCT date, e.g. "09/12/26 02:24 TCT / 08/12/26 20:24 CST".
        return tct + " / " + (cdate === tct.slice(0, 8) ? "" : cdate + " ") + g("hour") + ":" + g("minute") + " " + g("timeZoneName");
      } catch (e) {
        return tct;
      }
    }
    // t419u-t422u: Owner Dashboard Policies section uses the same dashboard format.
    const fmtPolicyTs = fmtCentral;
    function playerLink(id, name) {
      if (!id) return esc(name || "?");
      return `<a href="https://www.torn.com/profiles.php?XID=${encodeURIComponent(id)}" target="_blank" class="od-link">${esc(name || "?")} [${esc(id)}]</a>`;
    }
    // OIB-140: owner-only claim-history monitoring badge (admin rows carry monitored / monitored_note).
    function monitoredBadge(r) {
      if (!r || !r.monitored) return "";
      return ` <span class="od-badge od-b-orange" title="${esc(r.monitored_note || "Monitor claim history")}">Monitored</span>`;
    }
    function dashTable(headers, rows, empty) {
      if (!rows.length) return `<p class="od-empty">${esc(empty)}</p>`;
      const ths = headers.map((h, i) => {
        const label = (h && h.label) ? h.label : h;
        const sortable = !h || h.sort !== false;
        const right = h && h.right ? " od-r" : "";
        return sortable
          ? `<th class="${right.trim()}" data-col="${i}" data-click="sortDashTable" data-args='["$this"]'>${label} <span class="sort-ind text-slate-500">↕</span></th>`
          : `<th class="${right.trim()}">${label}</th>`;
      }).join("");
      return `<table class="od-table dash-sort"><thead><tr>${ths}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
    }
    // t169u: status pills for the owner dashboard (label is escaped; tone is one of a fixed set).
    function odBadge(label, tone) {
      return `<span class="od-badge od-b-${esc(tone || "mute")}">${esc(label)}</span>`;
    }
    const OD_POLICY_TONE = { active: "ok", pending: "warn", unpaid: "orange", expired: "mute", replaced: "mute", claimed: "vio", rejected: "bad" };
    const OD_CLAIM_TONE = { pending: "info", needs_review: "warn", paid: "ok", rejected: "bad" };
    const OD_OUTCOME_TONE = { claim_filed: "ok", needs_review: "warn", unverified: "warn", not_covered: "mute", max_claims: "vio" };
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
    function actBtn(label, call, color, extra) {
      // t327u: call = [functionName, ...args]; run by the page's click dispatcher (strict CSP: no inline onclick).
      // t169u: the colour argument keeps its old Tailwind strings; it picks one of the shared dashboard button styles.
      const c = String(color || "");
      const kind = /red/.test(c) ? "danger" : /green/.test(c) ? "ok" : /slate/.test(c) ? "muted" : /amber/.test(c) ? "warn" : "primary";
      const cls = extra ? (`od-btn od-btn-${kind} ${extra}`) : (`od-btn od-btn-xs od-btn-${kind}`);
      return `<button data-click="${esc(call[0])}" data-args="${esc(JSON.stringify(call.slice(1)))}" class="${cls}">${label}</button>`;
    }
    function copyText(text, ev, btn) {
      if (ev) ev.preventDefault();
      const value = String(text ?? "");
      // btn (t153u): a payment-panel Copy button shows "Copied" on itself; the owner dashboard keeps its dash-message feedback.
      const done = () => {
        if (btn) { btn.textContent = "Copied"; clearTimeout(btn._copiedTimer); btn._copiedTimer = setTimeout(() => { btn.textContent = "Copy"; }, 2000); return; }
        const el = document.getElementById("dash-message"); if (el) el.textContent = "Copied " + value;
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(value).then(done).catch(() => { window.prompt("Copy:", value); });
      } else {
        window.prompt("Copy:", value);
      }
    }
    function sendBlock(c) {
      if (!c.send_line) return "";
      return `<div class="od-send">${esc(c.send_line)}<br>`
        + `<button type="button" class="od-chip" data-click="copyText" data-args="${esc(JSON.stringify([String(c.send_amount), "$event"]))}">Copy amount</button>`
        + `<button type="button" class="od-chip" data-click="copyText" data-args="${esc(JSON.stringify([String(c.send_player_id), "$event"]))}">Copy ID</button>`
        + (c.send_url ? `<a href="${esc(c.send_url)}" target="_blank" rel="noopener" class="od-chip od-chip-go">Send Xanax</a>` : "")
        + `</div>`;
    }
    let dashTab = "ops";
    let dashPages = { claims: 0, policies: 0 };
    const DASH_PAGE = 200;
    function showDashTab(tab) {
      dashTab = tab;
      document.getElementById("dash-ops").classList.toggle("hidden", tab !== "ops");
      document.getElementById("dash-reports").classList.toggle("hidden", tab !== "reports");
      document.getElementById("dash-tab-ops").className = "od-tab" + (tab === "ops" ? " od-tab-on" : "");
      document.getElementById("dash-tab-reports").className = "od-tab" + (tab === "reports" ? " od-tab-on" : "");
      const uw = document.getElementById("dash-uw"), uwTab = document.getElementById("dash-tab-uw");
      if (uw) uw.classList.toggle("hidden", tab !== "uw");
      if (uwTab) uwTab.className = "od-tab" + (tab === "uw" ? " od-tab-on" : "");
      const st = document.getElementById("dash-settings"), stTab = document.getElementById("dash-tab-settings");   // t289u
      if (st) st.classList.toggle("hidden", tab !== "settings");
      if (stTab) stTab.className = "od-tab" + (tab === "settings" ? " od-tab-on" : "");
      if (tab === "settings" && typeof odSyncSales === "function") odSyncSales();
      if (tab === "settings" && typeof loadDaily === "function") loadDaily();   // t337u
      if (typeof odPlaceTestimonials === "function") odPlaceTestimonials(tab);   // OIB-128
      if ((tab === "settings" || tab === "ops") && typeof loadTestimonialsAdmin === "function") loadTestimonialsAdmin();   // t340u, OIB-128
      if (tab === "settings" && typeof loadVisitorExclusion === "function") loadVisitorExclusion();   // t341u
      if (typeof discordAlerts !== "undefined" && discordAlerts && typeof renderDiscordAlerts === "function") renderDiscordAlerts(discordAlerts);   // t300u: both places from the shared state
      if (tab === "reports") loadReportList();
      if (tab === "uw") loadUnderwriting();
      if (typeof odSetNavActive === "function" && document.getElementById("od-secnav")) {   // t296u
        if (tab !== "ops") odSetNavActive(tab);
        else if (["reports", "uw", "settings"].includes(odNavActive)) odSetNavActive("overview");
        odBindNavSpy();
      }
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
        + (offset > 0 ? `<button type="button" class="od-btn od-btn-muted od-btn-xs" data-click="odDashPage" data-args='["${key}", ${Math.max(0, offset - limit)}]'>Prev</button> ` : "")
        + (offset + limit < total ? `<button type="button" class="od-btn od-btn-muted od-btn-xs" data-click="odDashPage" data-args='["${key}", ${offset + limit}]'>Next</button>` : "");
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
      policies.concat(retiredPolicies).forEach(p => {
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
        if (res.status === 401) { odSessionExpired(); return; }   // t343u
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
      // t343u: never leave the list silently empty. An expired owner session (30 minutes, or any server restart or
      // redeploy) or a failed request now says so in the Reports card, and the list is fetched again next time.
      const desc = document.getElementById("report-desc");
      try {
        const data = await adminFetch("/api/admin/reports");
        const list = data && Array.isArray(data.reports) ? data.reports : [];
        if (!list.length) {
          if (desc) desc.textContent = !adminToken ? OD_SESSION_EXPIRED
            : "Could not load the report list" + (data && data.error ? ": " + data.error : ".") + " Open Reports again to retry.";
          return;
        }
        reportCatalog = list;
        const sel = document.getElementById("report-name");
        sel.innerHTML = reportCatalog.map(r => `<option value="${esc(r.name)}">${esc(r.title)}</option>`).join("");
        if (desc) desc.textContent = "";
      } catch (e) {
        if (desc) desc.textContent = "Could not load the report list. Check the connection, then open Reports again.";
      }
    }
    let reportShownQuery = null;   // t305u: the report + filters the displayed results belong to
    function reportQueryKey() {
      const n = (document.getElementById("report-name") || {}).value || "";
      return n + "?" + filterQuery();
    }
    function reportSelectionChanged() {   // t305u: don't leave results of another report/filter on screen as if current
      const stale = document.getElementById("report-stale");
      if (!stale) return;
      const has = !!((document.getElementById("report-table") || {}).innerHTML || "").trim();
      stale.hidden = !(has && reportShownQuery !== null && reportShownQuery !== reportQueryKey());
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
        if (data.error) { document.getElementById("report-totals").textContent = data.error; document.getElementById("report-table").innerHTML = ""; renderVisitorReport(n, null); return; }
        renderVisitorReport(n, data);   // t341u
        const tot = data.totals || {};
        document.getElementById("report-totals").textContent = Object.keys(tot).length
          ? "Totals: " + Object.entries(tot).map(([k,v]) => k + " " + (v === null || v === undefined ? "—" : v)).join(" · ") : "";
        const cols = data.columns || [];
        const rows = (data.rows || []).map(r => `<tr>${cols.map(c => `<td>${esc(c === "policy_type" ? policyDisplayName(r[c]) : (OWNER_TIME_COLS.has(c) && typeof r[c] === "number" && r[c] > 0 ? fmtCentral(r[c]) : ((c === "day" || c === "period") && typeof r[c] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(r[c]) ? tornDate(r[c]) : r[c])))}</td>`).join("")}</tr>`);   // t391u
        document.getElementById("report-table").innerHTML = dashTable(cols, rows, "No rows for this report.");
        reportShownQuery = reportQueryKey();
        reportSelectionChanged();
      } catch (e) {
        document.getElementById("report-totals").textContent = "Could not reach the server.";
      }
    }
    function hideDashboard() {
      adminToken = null;
      if (typeof clearOwnerPnl === "function") clearOwnerPnl();
      if (typeof stopVisitorTiles === "function") stopVisitorTiles();   // t343u
      document.getElementById("owner-dashboard").classList.add("hidden");
      const oc = document.getElementById("owner-controls"); if (oc) oc.classList.add("hidden");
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
        const dm = document.getElementById("dash-message"); if (dm && dm.textContent === OD_SESSION_EXPIRED) dm.textContent = "";   // t343u
        odMarkDashboardStale(false);   // t400u
        loadDashboard();
        startVisitorTiles();   // t343u: Overview visitor counter, refreshed every 60 s while the dashboard is open
        if (dashTab === "reports") loadReportList();
      } catch (e) {
        hideDashboard();
      }
    }

    async function ownerLogout() {   // t327u: ends every owner session on the server, then hides the dashboard
      const token = adminToken;
      try {
        if (token) await fetch(`${API_BASE}/api/admin/logout`, { method: "POST", headers: { "Authorization": `Bearer ${token}` } });
      } catch (e) {}
      hideDashboard();
      const msg = document.getElementById("dash-message"); if (msg) msg.textContent = "";
      alert("Logged out of the owner dashboard. Validate your API key again to log back in.");
    }

    async function adminFetch(path, body) {
      const res = await fetch(`${API_BASE}${path}`, {
        method: body ? "POST" : "GET",
        headers: Object.assign({ "Authorization": `Bearer ${adminToken}` }, body ? { "Content-Type": "application/json" } : {}),
        cache: "no-store",   // t400u
        body: body ? JSON.stringify(body) : undefined
      });
      const data = await res.json();
      if (res.status === 401) odSessionExpired();   // t343u
      return data;
    }
    // ---- t343u: expired owner session + visitor counter at the top of the Overview ----------------------------------
    var OD_SESSION_EXPIRED = "Owner session expired. Validate your API key again.";
    function odSessionExpired() {
      adminToken = null;
      const m = document.getElementById("dash-message"); if (m) m.textContent = OD_SESSION_EXPIRED;
      const d = document.getElementById("report-desc"); if (d && !reportCatalog.length) d.textContent = OD_SESSION_EXPIRED;
      const u = document.getElementById("od-visit-updated"); if (u) u.textContent = OD_SESSION_EXPIRED;
      stopVisitorTiles();
      odMarkDashboardStale(true);   // t400u: dim the stale tables/stats so old rows are not mistaken for live data
    }
    function odMarkDashboardStale(stale) {   // t400u
      const dash = document.getElementById("owner-dashboard");
      if (dash) dash.classList.toggle("od-dash-stale", !!stale);
      const oc = document.getElementById("owner-controls");
      if (oc) oc.classList.toggle("od-dash-stale", !!stale);
    }
    var visitorTilesTimer = null;
    function stopVisitorTiles() { if (visitorTilesTimer) { clearInterval(visitorTilesTimer); visitorTilesTimer = null; } }
    function startVisitorTiles() {
      stopVisitorTiles();
      loadVisitorTiles();
      visitorTilesTimer = setInterval(() => {
        const dash = document.getElementById("owner-dashboard");
        if (!adminToken || !dash || dash.classList.contains("hidden")) { stopVisitorTiles(); return; }
        loadVisitorTiles();
      }, 60000);
    }
    function setVisitTile(key, v) {
      const n = document.getElementById("od-visits-" + key), u = document.getElementById("od-visits-" + key + "-unique");
      if (n) { n.textContent = Number(v.views || 0).toLocaleString("en-US"); n.parentElement.setAttribute("data-zero", String(!v.views)); }
      if (u) u.textContent = Number(v.unique || 0).toLocaleString("en-US") + " unique";
    }
    async function loadVisitorTiles() {
      const upd = document.getElementById("od-visit-updated");
      if (!adminToken || !document.getElementById("od-visit-tiles")) return;
      try {
        const res = await fetch(`${API_BASE}/api/admin/visitors/summary`, { headers: odOwnerHeaders() });
        const d = await res.json().catch(() => ({}));
        if (res.status === 401) { odSessionExpired(); return; }
        if (!res.ok || !d.today) { if (upd) upd.textContent = "Visitor counts could not be loaded."; return; }
        setVisitTile("today", d.today); if (d.yesterday) setVisitTile("yesterday", d.yesterday);   // t406u
        setVisitTile("week", d.week); setVisitTile("month", d.month);
        if (d.last_month) setVisitTile("last-month", d.last_month);   // t407u
        if (d.year) setVisitTile("year", d.year);   // t408u
        if (upd) upd.textContent = "Updated " + (d.generated_at ? fmtCentral(d.generated_at) : d.updated_tct + " TCT");   // t391u
      } catch (e) { if (upd) upd.textContent = "Visitor counts could not be loaded."; }
    }

    async function loadDashboard() {
      if (!adminToken) return;
      if (typeof loadVisitorTiles === "function") loadVisitorTiles();
      if (typeof loadOwnerPnl === "function") loadOwnerPnl();
      if (typeof loadHjRefunds === "function") loadHjRefunds();
      if (typeof renderMonitored === "function") renderMonitored();   // OIB-140   // t368u   // t343u: Overview (re)load refreshes the visitor counter
      if (typeof loadSalesStatus === "function") loadSalesStatus();   // t305u: Refresh also re-reads the sales switch
      fillFilterTypes();
      try {
        const d = await adminFetch("/api/admin/dashboard");
        if (d.error) { document.getElementById("dash-message").textContent = d.error; return; }
        if (filtersActive() || dashPages.claims || dashPages.policies || showClosedUnmatched) {
          const cq = filterQuery({ which: currentFilters().claim_status ? "all" : "open", limit: DASH_PAGE, offset: dashPages.claims || 0 });
          const pq = filterQuery({ limit: DASH_PAGE, offset: dashPages.policies || 0 });
          const uq = filterQuery({ which: showClosedUnmatched ? "all" : "open", limit: DASH_PAGE, offset: 0 });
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
        if (showClosedForwards) {
          try { const fwc = await adminFetch("/api/admin/forwards?show_closed=1"); forwardsClosedRows = (fwc && !fwc.error && Array.isArray(fwc)) ? fwc : (fwc && fwc.items) || null; }
          catch (e) { forwardsClosedRows = null; }
        }
        renderDashboard(d);
      } catch (e) {
        document.getElementById("dash-message").textContent = "Could not reach the server.";
      }
    }

    // Owner-only Profit & Loss. textContent only; data comes from /api/admin/pnl.
    var odPnlData = null;
    var odPnlPeriod = "daily";
    var odPnlRequest = 0;

    function clearOwnerPnl() {
      odPnlData = null;
      odPnlRequest = (odPnlRequest || 0) + 1;
      ["od-pnl-tiles", "od-pnl-table", "od-pnl-status", "od-pnl-range", "od-pnl-owed"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = "";
      });
    }

    function renderOwnerPnl() {
      const tiles = document.getElementById("od-pnl-tiles");
      const tableBox = document.getElementById("od-pnl-table");
      if (!tiles || !tableBox) return;
      const periods = [
        ["daily", "Daily", "Last 7 days (TCT / UTC)"],
        ["weekly", "Weekly", "Last 8 weeks, Monday–Sunday (TCT / UTC)"],
        ["monthly", "Monthly", "Last 12 months (TCT / UTC)"],
        ["annual", "Annual", "All years with recorded activity (TCT / UTC)"]
      ];
      document.querySelectorAll("#od-pnl [data-pnl-period]").forEach(btn => {
        const selected = btn.getAttribute("data-pnl-period") === odPnlPeriod;
        btn.classList.toggle("od-tab-on", selected);
        btn.setAttribute("aria-pressed", String(selected));
        if (!btn.hasAttribute("data-pnl-bound")) {
          btn.setAttribute("data-pnl-bound", "1");
          btn.addEventListener("click", () => {
            odPnlPeriod = btn.getAttribute("data-pnl-period");
            renderOwnerPnl();
          });
        }
      });
      const d = odPnlData;
      if (!d) return;
      const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text !== undefined) e.textContent = text;
        return e;
      };
      const n = v => Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
      const x = v => n(v) + " Xanax";
      const usd = v => (Number(v || 0) < 0 ? "-$" : "$") + n(Math.abs(Number(v || 0)));
      const tone = v => Number(v) > 0 ? "od-pnl-profit" : Number(v) < 0 ? "od-pnl-loss" : "od-pnl-zero";
      const margin = v => v === null || v === undefined ? "—" : n(v) + "%";
      tiles.textContent = "";
      periods.forEach(([key, name]) => {
        const p = d.current[key];
        const tile = el("div", "od-pnl-tile");
        tile.setAttribute("data-pnl-tile", key);
        tile.appendChild(el("h4", "od-pnl-name", name));
        tile.appendChild(el("p", "od-pnl-date", p.label));
        const result = p.net_xanax > 0 ? "Net Profit" : p.net_xanax < 0 ? "Net Loss" : "Break-even";
        tile.appendChild(el("p", "od-pnl-result", result));
        tile.appendChild(el("p", "od-pnl-net " + tone(p.net_xanax), x(p.net_xanax)));
        tile.appendChild(el("p", "od-pnl-usd", "Estimated " + usd(p.net_usd)));
        const list = el("dl", "od-pnl-lines");
        const lines = [["Premiums", p.premiums_xanax], ["Claims", p.claims_xanax], ["Refunds", p.refunds_xanax]];
        if (p.referrals_xanax > 0) lines.push(["Referrals", p.referrals_xanax]);
        lines.forEach(([label, value]) => {
          const row = el("div", "od-pnl-line");
          row.append(el("dt", "", label), el("dd", "", x(value)));
          list.appendChild(row);
        });
        const m = el("div", "od-pnl-line");
        m.append(el("dt", "", "Margin"), el("dd", "", margin(p.margin_pct)));
        list.appendChild(m);
        tile.appendChild(list);
        tiles.appendChild(tile);
      });

      const chosen = periods.find(p => p[0] === odPnlPeriod) || periods[0];
      document.getElementById("od-pnl-range").textContent = chosen[2];
      const table = el("table", "od-table od-pnl-table");
      const head = el("thead", "");
      const hr = el("tr", "");
      ["Period", "Policies", "Premiums", "Claims Paid", "Refunds", "Referrals", "Net P&L (Xanax)", "Net P&L (USD)", "Margin"].forEach((label, i) => {
        const th = el("th", i ? "od-r" : "", label);
        th.setAttribute("scope", "col");
        hr.appendChild(th);
      });
      head.appendChild(hr);
      table.appendChild(head);
      const body = el("tbody", "");
      (d.history[chosen[0]] || []).forEach(p => {
        const tr = el("tr", "");
        const cells = [
          [p.label, "od-nowrap"],
          [n(p.policies_count), "od-r"],
          [n(p.premiums_xanax), "od-r"],
          [n(p.claims_xanax), "od-r"],
          [n(p.refunds_xanax), "od-r"],
          [n(p.referrals_xanax), "od-r"],
          [n(p.net_xanax), "od-r od-pnl-value " + tone(p.net_xanax)],
          [usd(p.net_usd), "od-r od-nowrap od-pnl-value " + tone(p.net_usd)],
          [margin(p.margin_pct), "od-r"]
        ];
        cells.forEach(([text, cls]) => tr.appendChild(el("td", cls, text)));
        body.appendChild(tr);
      });
      table.appendChild(body);
      tableBox.textContent = "";
      tableBox.appendChild(table);
      const owed = d.refunds_owed || { count: 0, xanax: 0 };
      document.getElementById("od-pnl-owed").textContent = owed.count > 0
        ? "Refunds still owed on rejected policies: " + x(owed.xanax) + " (" + n(owed.count) + "). These are deducted when marked refunded."
        : "";
    }

    async function loadOwnerPnl() {
      if (!adminToken || !document.getElementById("od-pnl")) return;
      const token = adminToken;
      const seq = ++odPnlRequest;
      try {
        const d = await adminFetch("/api/admin/pnl");
        if (seq !== odPnlRequest || token !== adminToken) return;
        if (!d || d.error || !d.current || !d.history) throw new Error("P&L unavailable");
        odPnlData = d;
        renderOwnerPnl();
        document.getElementById("od-pnl-status").textContent = "Updated " + fmtCentral(d.generated_at);
      } catch (e) {
        if (seq !== odPnlRequest) return;
        const status = document.getElementById("od-pnl-status");
        if (status) status.textContent = "Profit & Loss could not be loaded.";
      }
    }

    document.addEventListener("DOMContentLoaded", () => {
      // Bind the period buttons even before the first dashboard request completes.
      if (document.getElementById("od-pnl")) renderOwnerPnl();
    });

    // Owner stats panel (t157u): built with textContent only; the numbers come from /api/admin/dashboard (owner auth).
    function renderOwnerStats(st) {
      const box = document.getElementById("owner-stats-tiles");
      if (!box) return;
      st = st || {};
      const n = v => Number(v || 0).toLocaleString("en-US");
      const tiles = [
        ["Policies sold", n(st.policies_sold), n(st.policies_registered) + " registered"],
        ["Claims", n(st.claims_total), n(st.claims_paid) + " paid · " + n(st.claims_pending) + " pending · " + n(st.claims_denied) + " denied" +
          (st.claims_needs_review ? " · " + n(st.claims_needs_review) + " in review" : "")],
        ["Xanax paid out", n(st.xanax_paid_total), "on " + n(st.claims_paid) + " paid claims"],
        ["$ equivalent", "$" + n(st.usd_paid_priced), st.paid_claims_unpriced
          ? n(st.paid_claims_unpriced) + " claim" + (st.paid_claims_unpriced === 1 ? "" : "s") + " unpriced (" + n(st.xanax_paid_unpriced) + " Xanax)"
          : "all paid claims priced"]
      ];
      const tones = ["od-tone-sky", "od-tone-violet", "od-tone-amber", "od-tone-green"];
      box.textContent = "";
      tiles.forEach(([label, value, sub], i) => {
        const t = document.createElement("div");
        t.className = "od-tile " + tones[i % tones.length];
        const a = document.createElement("p"); a.className = "od-tile-label"; a.textContent = label;
        const b = document.createElement("p"); b.className = "od-tile-num"; b.textContent = value;
        const c = document.createElement("p"); c.className = "od-tile-sub"; c.textContent = sub;
        t.append(a, b, c);
        box.appendChild(t);
      });
    }

    // Liability & reserve (t198u): section 1 of the owner underwriting report (/api/admin/liability, owner auth). textContent only.
    // Underwriting & Reserves (t199u): one owner-only call (/api/admin/underwriting); every section renders with textContent only.
    const uwN = v => Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
    function uwTiles(id, tiles, tones) {
      const box = document.getElementById(id);
      if (!box) return;
      tones = tones || ["od-tone-amber", "od-tone-violet", "od-tone-sky", "od-tone-green"];
      box.textContent = "";
      tiles.forEach(([label, value, sub], i) => {
        const el = document.createElement("div");
        el.className = "od-tile " + tones[i % tones.length];
        const a = document.createElement("p"); a.className = "od-tile-label"; a.textContent = label;
        const b = document.createElement("p"); b.className = "od-tile-num"; b.textContent = value;
        const c = document.createElement("p"); c.className = "od-tile-sub"; c.textContent = sub || "";
        el.append(a, b, c);
        box.appendChild(el);
      });
    }
    function uwTable(id, cols, rows, empty) {
      const box = document.getElementById(id);
      if (!box) return;
      box.textContent = "";
      const t = document.createElement("table"); t.className = "od-table";
      const hr = document.createElement("tr");
      cols.forEach(([label]) => { const th = document.createElement("th"); th.textContent = label; hr.appendChild(th); });
      const th = document.createElement("thead"); th.appendChild(hr); t.appendChild(th);
      const tb = document.createElement("tbody");
      (rows || []).forEach(r => {
        const tr = document.createElement("tr");
        cols.forEach(([, f]) => { const td = document.createElement("td"); td.textContent = f(r); tr.appendChild(td); });
        tb.appendChild(tr);
      });
      if (!(rows || []).length) {
        const tr = document.createElement("tr"); const td = document.createElement("td");
        td.colSpan = cols.length; td.textContent = empty || "No data yet."; tr.appendChild(td); tb.appendChild(tr);
      }
      t.appendChild(tb); box.appendChild(t);
    }
    function uwText(id, text) { const el = document.getElementById(id); if (el) el.textContent = text || ""; }
    const uwPct = v => v === null || v === undefined ? "–" : uwN(v * 100) + "%";
    const uwType = r => (r.name || r.policy_type) + (r.multiplier ? " " + r.multiplier + "x" : "");

    async function loadUnderwriting() {
      if (!adminToken) return;
      uwText("uw-message", "");
      try {
        const rx = (document.getElementById("uw-reserve-xanax") || {}).value || "", rc = (document.getElementById("uw-reserve-cash") || {}).value || "";
        const body = rx || rc ? Object.assign({}, rx ? { reserve: parseInt(rx, 10) } : {}, rc ? { cash: parseInt(rc, 10) } : {}) : null;
        const d = body ? await adminFetch("/api/admin/underwriting", body) : await adminFetch("/api/admin/underwriting");
        if (!d || d.error || !d.liability) { uwText("uw-message", (d && d.error) || "Could not load the underwriting report."); return; }
        renderUnderwriting(d);
      } catch (e) { uwText("uw-message", "Could not reach the server."); }
    }
    async function loadLiability() { return loadUnderwriting(); }

    function renderUnderwriting(d) {
      uwText("uw-asof", "As of " + fmtCentral(d.generated_at));   // t391u
      renderLiability(d.liability);
      if (d.premiums) renderUwPremiums(d.premiums);
      if (d.claims) renderUwClaims(d.claims);
      if (typeof renderUwMore === "function") renderUwMore(d);
    }

    function renderUwPremiums(P) {
      const t = P.totals || {}, x = P.excluded || {};
      uwTiles("uw-premiums-tiles", [
        ["Collected", uwN(t.collected) + " Xanax", uwN(t.policies) + " paid policies"],
        ["Earned", uwN(t.earned) + " Xanax", uwN(t.fully_earned_policies) + " fully earned · " + uwN(t.in_force_policies) + " in force"],
        ["Unearned", uwN(t.unearned) + " Xanax", "premium for coverage still to run"],
        ["Excluded", uwN(x.test_policies) + " test · " + uwN(x.refunded_policies) + " refunded", uwN(x.refunded_premium) + " Xanax refunded"]
      ], ["od-tone-green", "od-tone-sky", "od-tone-violet", "od-tone-amber"]);
      uwTable("uw-premiums-table", [["Policy", uwType], ["Policies", r => uwN(r.policies)], ["Collected", r => uwN(r.collected)],
        ["Earned", r => uwN(r.earned)], ["Unearned", r => uwN(r.unearned)]], P.by_type, "No paid policies yet.");
      uwText("uw-premiums-basis", P.method);
    }

    function renderUwClaims(C) {
      const t = C.totals || {};
      uwTiles("uw-claims-tiles", [
        ["Paid claims", uwN(t.paid_xanax) + " Xanax", uwN(t.paid_count) + " claims paid"],
        ["To pay", uwN(t.to_pay_xanax) + " Xanax", uwN(t.to_pay_count) + " waiting to be paid"],
        ["In review", uwN(t.review_stored_xanax) + " Xanax", uwN(t.review_count) + " claims · up to " + uwN(t.review_upper_xanax) + " Xanax"],
        ["Outstanding", uwN(t.outstanding_xanax) + " Xanax", uwN(t.denied_count) + " denied (not counted)"]
      ], ["od-tone-amber", "od-tone-violet", "od-tone-sky", "od-tone-green"]);
      uwTable("uw-claims-table", [["Policy", uwType], ["Paid", r => uwN(r.paid_count) + " · " + uwN(r.paid_xanax)],
        ["To pay", r => uwN(r.to_pay_count) + " · " + uwN(r.to_pay_xanax)], ["In review", r => uwN(r.review_count) + " · " + uwN(r.review_stored_xanax)],
        ["Outstanding", r => uwN(r.outstanding_xanax)]], C.by_type, "No claims yet.");
      uwText("uw-claims-basis", C.method);
    }

    const uwSample = v => v === "ok" ? "ok" : (v === "low sample" ? "Low sample" : "Insufficient data");
    function renderUwMore(d) {
      if (d.expected) renderUwExpected(d.expected);
      if (d.od_rates) renderUwOdRates(d.od_rates);
      if (typeof renderUwFinance === "function") renderUwFinance(d);
    }

    function renderUwExpected(E) {
      const t = E.totals || {};
      uwTiles("uw-expected-tiles", [
        ["Expected claims", uwN(t.expected_claims), "on " + uwN(t.in_force_policies) + " in-force policies"],
        ["Expected cost", uwN(t.expected_xanax) + " Xanax", "estimate, not a maximum"],
        ["Insufficient data", uwN(t.insufficient_policies) + " policies", "not estimated · max " + uwN(t.insufficient_max_liability) + " Xanax"]
      ], ["od-tone-violet", "od-tone-amber", "od-tone-sky"]);
      uwTable("uw-expected-table", [["Policy", r => r.name || r.policy_type], ["Completed", r => uwN(r.completed_policies)],
        ["Claims / policy", r => r.frequency === null ? "–" : uwN(r.frequency)], ["Sample", r => uwSample(r.sample)],
        ["In force", r => uwN(r.in_force_policies)],
        ["Expected claims", r => r.expected_claims === null ? "Insufficient data" : uwN(r.expected_claims)],
        ["Expected Xanax", r => r.expected_xanax === null ? "Insufficient data" : uwN(r.expected_xanax)]], E.by_type, "No in-force policies.");
      uwText("uw-expected-basis", E.method);
    }

    function renderUwOdRates(O) {
      const rate = r => r.per_100_days === null ? "–" : uwN(r.per_100_days);
      const common = [["Covered days", r => uwN(r.covered_days)], ["Overdoses", r => uwN(r.overdoses)], ["Per 100 days", rate], ["Sample", r => uwSample(r.sample)]];
      uwTable("uw-od-drug", [["Drug", r => r.drug_name]].concat(common), O.by_drug, "No covered exposure yet.");
      uwTable("uw-od-class", [["Drug", r => r.drug_name], ["Class", r => r.risk_class]].concat(common), O.by_risk_class, "No covered exposure yet.");
      uwTable("uw-od-type", [["Policy", r => r.name], ["Drug", r => r.drug_name]].concat(common), O.by_policy_type, "No covered exposure yet.");
      uwText("uw-odrates-basis", O.method);
    }

    function renderUwFinance(d) {
      if (d.referrals) {
        const R = d.referrals;
        uwTiles("uw-referrals-tiles", [
          ["Outstanding", uwN(R.outstanding_xanax) + " Xanax", "queued + accrued"],
          ["Queued payouts", uwN(R.queued_xanax) + " Xanax", uwN(R.queued_count) + " payouts · " + uwN(R.queued_commission_xanax) + " commission · " + uwN(R.queued_welcome_xanax) + " welcome"],
          ["Accrued", R.carry + " Xanax", "commission below a whole Xanax"],
          ["Paid, unconfirmed", uwN(R.marked_paid_no_transfer_xanax) + " Xanax", uwN(R.marked_paid_no_transfer_count) + " marked paid · no transfer recorded" + ((R.issues || []).length ? " · " + R.issues.length + " ledger issues" : "")]
        ], ["od-tone-violet", "od-tone-amber", "od-tone-sky", "od-tone-green"]);
        uwText("uw-referrals-basis", R.method);
      }
      if (d.reserves) {
        const V = d.reserves, yn = v => v === null || v === undefined ? "–" : (v ? "Yes" : "No");
        let gapLine;
        if (V.available_xanax === null) {
          gapLine = "Data gap: " + (V.gap || "No Xanax count is available.") + " Enter what you hold to compare (not saved).";
        } else if (V.what_if) {
          gapLine = "Using your what-if amounts (not saved)." + (V.held_xanax !== null && V.held_xanax !== undefined ? " Xanax held: " + uwN(V.held_xanax) + " (" + V.held_source_label + ")." : "") + " Cash balance is not fetched unless entered as a what-if.";
        } else {
          gapLine = "Using the Xanax you hold: " + uwN(V.held_xanax) + " (" + V.held_source_label + "), the same figure as At-a-glance. Cash balance is not fetched unless entered as a what-if.";
        }
        uwText("uw-reserves-gap", gapLine);
        uwTiles("uw-reserves-tiles", [
          ["Available", V.available_xanax === null ? "Not recorded" : uwN(V.available_xanax) + " Xanax",
            (V.xanax_used_from && V.xanax_used_from !== "what-if" ? "Xanax held: " + uwN(V.held_xanax) + " (" + V.held_source_label + ") · " : "") +
            (V.cash_reserve === null ? (V.xanax_used_from === "what-if" ? "what-if Xanax (not saved) · no cash entered" : "no cash entered") : (V.cash_in_xanax === null ? "$" + uwN(V.cash_reserve) + " (no recorded Xanax price)" : "$" + uwN(V.cash_reserve) + " = " + uwN(V.cash_in_xanax) + " Xanax at $" + uwN(V.xanax_price_usd)))],
          ["Maximum need", uwN(V.max_need_xanax) + " Xanax", "covered: " + yn(V.covers_max) + (V.shortfall_max ? " · short " + uwN(V.shortfall_max) : "")],
          ["Expected need", uwN(V.expected_need_xanax) + " Xanax", "covered: " + yn(V.covers_expected)],
          ["Xanax price", V.xanax_price_usd ? "$" + uwN(V.xanax_price_usd) : "Not recorded", "configured price per Xanax"]
        ], ["od-tone-green", "od-tone-amber", "od-tone-sky", "od-tone-violet"]);
        uwText("uw-reserves-basis", V.method);
      }
      if (d.profitability) {
        const F = d.profitability, t = F.totals || {};
        uwTiles("uw-profit-tiles", [
          ["Profit", uwN(t.profit) + " Xanax", "after claims and referral costs"],
          ["Earned premium", uwN(t.earned) + " Xanax", uwN(t.collected) + " collected"],
          ["Loss ratio", uwPct(t.loss_ratio), "claims / earned premium"],
          ["Combined ratio", uwPct(t.combined_ratio), "incl. " + uwN(t.commissions) + " commission + " + uwN(t.welcome_rewards) + " welcome"]
        ], ["od-tone-green", "od-tone-sky", "od-tone-amber", "od-tone-violet"]);
        uwTable("uw-profit-table", [["Policy", uwType], ["Earned", r => uwN(r.earned)], ["Paid claims", r => uwN(r.paid_claims)],
          ["Outstanding", r => uwN(r.outstanding_claims)], ["Commission", r => uwN(r.commissions)], ["Profit", r => uwN(r.profit)],
          ["Loss ratio", r => uwPct(r.loss_ratio)]], F.by_type, "No paid policies yet.");
        uwText("uw-profit-basis", F.method);
      }
    }

    function renderLiability(L) {
      const box = document.getElementById("uw-liability-tiles");
      if (!box || !L) return;
      const n = v => Number(v || 0).toLocaleString("en-US");
      const t = L.totals || {}, o = L.claims_owed || {};
      const tiles = [
        ["Max outstanding liability", n(t.max_outstanding_liability) + " Xanax", n(t.possible_claims) + " possible claims on " + n(t.policies) + " policies"],
        ["Claims to pay", n(o.to_pay_xanax) + " Xanax", n(o.to_pay_count) + " claim" + (o.to_pay_count === 1 ? "" : "s") + " waiting to be paid"],
        ["Claims in review", "up to " + n(o.review_upper_xanax) + " Xanax", n(o.review_count) + " claim" + (o.review_count === 1 ? "" : "s") + " · " + n(o.review_stored_xanax) + " Xanax calculated"],
        ["Total exposure", n(L.total_exposure) + " Xanax", n(t.covered_now) + " covered now · " + n(t.in_claim_window) + " in 24h claim window"]
      ];
      const tones = ["od-tone-amber", "od-tone-violet", "od-tone-sky", "od-tone-green"];
      box.textContent = "";
      tiles.forEach(([label, value, sub], i) => {
        const el = document.createElement("div");
        el.className = "od-tile " + tones[i % tones.length];
        const a = document.createElement("p"); a.className = "od-tile-label"; a.textContent = label;
        const b = document.createElement("p"); b.className = "od-tile-num"; b.textContent = value;
        const c = document.createElement("p"); c.className = "od-tile-sub"; c.textContent = sub;
        el.append(a, b, c);
        box.appendChild(el);
      });
      const r = L.reserve || {};
      document.getElementById("uw-liability-reserve").textContent = r.configured
        ? (r.source && r.source !== "request" ? "Xanax held: " : "Reserve ") + n(r.xanax) + " Xanax" + (r.source && r.source !== "request" && r.source_label ? " (" + r.source_label + ")" : "") + ": " + (r.covers ? "covers the total exposure." : "short by " + n(r.shortfall) + " Xanax.")
        : "No Xanax count is available; compare the total exposure with the Xanax you hold (what-if input).";
      const body = document.getElementById("uw-liability-types");
      body.textContent = "";
      (L.by_type || []).forEach(g => {
        const tr = document.createElement("tr");
        [g.name, g.multiplier + "x", n(g.policies), n(g.possible_claims), n(g.liability) + " Xanax"].forEach(v => {
          const td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
        });
        body.appendChild(tr);
      });
      if (!(L.by_type || []).length) {
        const tr = document.createElement("tr"); const td = document.createElement("td");
        td.colSpan = 5; td.textContent = "No active paid policies can produce a claim right now."; tr.appendChild(td); body.appendChild(tr);
      }
      document.getElementById("uw-liability-basis").textContent = L.basis || "";
    }

    async function setClaimPrice(ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      const id = parseInt(document.getElementById("stat-price-claim").value, 10);
      const price = parseInt(document.getElementById("stat-price-usd").value, 10);
      if (!(id > 0) || !(price > 0)) { document.getElementById("dash-message").textContent = "Enter a claim number and a whole-dollar price."; return; }
      await dashAct(`/api/admin/claims/${id}/price`, { price });
    }

    function renderDashboard(d) {
      const s = d.summary || {};
      const pl = s.potential_losses || {};
      const fmtLoss = v => { const x = Number(v) || 0; return x === 0 ? "0" : String(Math.round(x * 10) / 10); };
      const pct = v => `${Math.round((Number(v) || 0) * 1000) / 10}%`;
      const INV_SOURCE = { inventory: "Torn inventory", manual: "Manual reserve", ledger: "Ledger estimate" };
      const okc = document.getElementById("od-owner-key-check");   // t319u: safe owner key diagnostic (never the key)
      if (okc) {
        const t = d.summary && typeof d.summary.ownerKeyCheck === "string" ? d.summary.ownerKeyCheck : "";
        okc.hidden = !t;
        okc.textContent = t ? "Owner key check: " + t + "." : "";
      }
      if (typeof renderOwnerStats === "function") renderOwnerStats(d.stats);
      if (dashTab === "uw" && typeof loadUnderwriting === "function") loadUnderwriting();
      // t169u: big number, small label, an icon and an accent colour per tile; a zero value is dimmed.
      const tile = (label, value, sub, icon, tone) => `<div class="od-tile od-tone-${tone}" data-zero="${Number(value) === 0}"><p class="od-tile-label"><svg class="od-ico" aria-hidden="true"><use href="#od-i-${icon}"/></svg>${label}</p><p class="od-tile-num">${esc(value)}</p>${sub ? `<p class="od-tile-sub">${esc(sub)}</p>` : `<p class="od-tile-sub">&nbsp;</p>`}</div>`;
      document.getElementById("dash-summary").innerHTML = [
        tile("Pending payments", s.pending_payments, `${s.pending_payments_xanax} Xanax expected`, "hourglass", "violet"),
        tile("Active policies", s.active_policies, "", "shield", "green"),
        tile("Xanax owed", s.xanax_owed, `${s.claims_to_pay_xanax} claims + ${s.refunds_owed_xanax} refunds`, "pill", "amber"),
        tile("Xanax received", s.xanax_received, `${s.xanax_paid_out} paid out, ${s.xanax_refunded} refunded`, "inbox", "sky"),
        tile("Claims to pay", s.claims_to_pay, "", "claim", "amber"),
        tile("Claims needing review", s.claims_needing_review, "", "alert", "orange"),
        tile("Refunds owed", s.refunds_owed, `${s.refunds_owed_xanax} Xanax`, "undo", "red"),
        tile("Unmatched payments", s.unmatched_open, `${s.unmatched_open_xanax} Xanax` + (s.unmatched_new ? ` · ${s.unmatched_new} new` : ""), "inbox", "pink"),
        // t415u/t416u: expected losses over policies in force (base OD chance, no Overdose X perks) and current Xanax inventory.
        tile("Expected losses", pl.expected_xanax === undefined ? "—" : `${fmtLoss(pl.expected_xanax)} Xanax`,
             pl.active_policies === undefined ? "" : `${pl.active_policies} active · no-ODX risk (Xanax ${pct(pl.rates && pl.rates.xanax)}, Ecstasy ${pct(pl.rates && pl.rates.ecstasy)})`, "trend", "orange"),
        tile("Xanax inventory", pl.inventory_xanax === null || pl.inventory_xanax === undefined ? "—" : `${pl.inventory_xanax} Xanax`,
             pl.inventory_xanax === null || pl.inventory_xanax === undefined ? "not available" : (INV_SOURCE[pl.inventory_source] || pl.inventory_source_label || ""), "dollar", "green")
      ].join("");
      renderDiscordAlerts(discordStateFrom(s));   // t295u/t300u: shared state for Overview and Settings
      refreshDiscordAlerts();                     // t300u: confirm from the owner-only notify endpoint
      document.getElementById("dash-status").textContent =
        (s.owner_key_configured ? "" : "No owner key on the server: payments and overdoses are not detected automatically. ") +
        `Last payment check: ${fmtCentral(s.last_payment_check)}. Last overdose check: ${fmtCentral(s.last_overdose_check)}.`;
      const setCount = (id, n, hot) => { const el = document.getElementById(id); if (el) { el.textContent = String(n); el.setAttribute("data-hot", hot && n > 0 ? "true" : "false"); } };
      setCount("dash-claims-count", (d.claims || []).length, true);
      setCount("dash-unmatched-count", (d.unmatched || []).length, true);
      const newBadge = document.getElementById("dash-unmatched-new"), seenBtn = document.getElementById("dash-unmatched-seen");
      if (newBadge) { newBadge.hidden = !s.unmatched_new; newBadge.textContent = s.unmatched_new ? `${s.unmatched_new} new` : ""; }
      if (seenBtn) seenBtn.hidden = !s.unmatched_new;
      const closedBox = document.getElementById("dash-unmatched-closed"); if (closedBox) closedBox.checked = showClosedUnmatched;
      setCount("dash-refunds-count", (d.refunds || []).length, true);
      setCount("dash-pending-count", (d.pending_payments || []).length, false);
      setCount("dash-overdoses-count", (d.overdoses || []).length, false);
      setCount("dash-policies-count", ((d.policiesPage && d.policiesPage.total) ?? ((d.policiesPage && d.policiesPage.items) || []).length), false);

      const polCell = (name, id) => `<div class="od-strong">${esc(name)}</div><div class="od-sub">ID ${esc(id)}</div>`;
      document.getElementById("dash-claims").innerHTML = dashTable(
        ["Claim", "Player", "Policy", "Drug", "OD time", { label: "Payout", right: true }, "Status", "Verification", "Note", ""],
        (d.claims || []).map(c => `<tr>
          <td><span class="od-id">#${esc(c.id)}</span><div class="od-sub">${esc(c.source)}</div></td>
          <td>${playerLink(c.player_id, c.player_name)}${monitoredBadge(c)}${sendBlock(c)}</td>
          <td><div class="od-strong">${esc(policyDisplayName(c.policy_type))} <span class="od-sub">(ID ${esc(c.policy_id)})</span></div><div class="od-sub">${esc(c.premium)} Xanax${c.has_overdose_x ? (c.odx_source === "declared" ? ", Overdose X (declared)" : ", Overdose X") : ""}</div></td>
          <td>${esc(c.drug || "?")}</td>
          <td class="od-nowrap">${fmtCentral(c.od_time)}</td>
          <td class="od-r od-num" title="${esc(c.payout_breakdown ? c.payout_breakdown.formula : "")}"><span class="od-payout">${c.payout ?? "?"}</span><div class="od-sub">${esc(c.payout_breakdown ? c.payout_breakdown.formula : "")}</div><div class="od-sub">${esc(c.odx_summary || "")}</div></td>
          <td>${odBadge(c.status_label, OD_CLAIM_TONE[c.status] || "mute")}</td>
          <td class="od-verify ${c.verify_verdict === "confirmed" ? "od-verify-ok" : "od-verify-warn"}">${esc(c.verification || "—")}</td>
          <td class="od-note">${esc(c.note || "")}${c.manual_text || c.source === "manual" ? `<div class="od-sub">${esc((c.manual_text || c.event_text || "").slice(0, 200))}</div>` : ""}</td>
          <td><div class="od-actions">${c.status === "needs_review" ? actBtn("Approve", ["claimAction", c.id, "approve", c.policy_type], "bg-green-700 hover:bg-green-600") : ""}${c.status === "pending" ? `<button data-confirm="${esc(c.confirm_paid || "")}" data-click="claimAction" data-args='[${c.id}, "paid", "$this"]' class="od-btn od-btn-xs od-btn-ok">Mark paid</button>` : ""}${actBtn("Deny", ["claimAction", c.id, "deny"], "bg-red-800 hover:bg-red-700")}</div></td>
        </tr>`), "Nothing waiting. New claims appear here.");

      const fw = document.getElementById("dash-forwards");
      if (fw) {
        setCount("dash-forwards-count", (d.forwards || []).length, true);
        const fwClosedBox = document.getElementById("dash-forwards-closed"); if (fwClosedBox) fwClosedBox.checked = showClosedForwards;
        const fwRows = (showClosedForwards && forwardsClosedRows) ? forwardsClosedRows : (d.forwards || []);
        const fwOpen = r => r.open !== undefined ? !!r.open : (!["filed", "merged", "not_overdose"].includes(r.outcome) && !r.resolved_at);
        const fwResult = r => fwOpen(r) ? r.outcome : (r.resolution || r.outcome);
        fw.innerHTML = dashTable(
          ["Forwarded", "From", "Overdose", "Drug", "Result", "Reason", "Actions"],
          fwRows.map(r => `<tr${fwOpen(r) ? "" : ' class="od-row-closed"'}>
          <td class="od-nowrap">${fmtCentral(r.event_time)}</td>
          <td>${r.sender_id ? playerLink(r.sender_id, r.sender_name) : esc(r.sender_name || "?")}${monitoredBadge(r)}</td>
          <td class="od-nowrap">${r.od_time ? fmtCentral(r.od_time) : "—"}</td>
          <td>${esc(r.drug || "—")}</td>
          <td>${odBadge(esc(fwResult(r)), fwOpen(r) ? (r.outcome === "needs_review" ? "warn" : "mute") : ({ duplicate: "info", dismissed: "mute", filed: "ok", merged: "ok" }[fwResult(r)] || "mute"))}${r.policy_id ? `<div class="od-sub">policy #${esc(r.policy_id)}</div>` : ""}${!fwOpen(r) && r.claim_id ? `<div class="od-sub">claim #${esc(r.claim_id)}</div>` : ""}${!fwOpen(r) && r.resolved_at ? `<div class="od-sub">Closed ${esc(fmtCentral(r.resolved_at))}</div>` : ""}</td>
          <td class="od-note" title="${esc(r.raw_text || "")}">${esc(r.reason || "")}${!fwOpen(r) && r.resolved_note ? `<div class="od-sub">Note: ${esc(r.resolved_note)}</div>` : ""}</td>
          <td>${fwOpen(r) ? `<div class="od-actions">${actBtn("File claim", ["forwardFileClaim", r.id, r.policy_id || ""], "bg-green-700 hover:bg-green-600")}${actBtn("Duplicate", ["forwardResolve", r.id, "duplicate"], "bg-slate-600 hover:bg-slate-500")}${actBtn("Dismiss", ["forwardResolve", r.id, "dismiss"], "bg-slate-600 hover:bg-slate-500")}</div>` : ""}</td>
        </tr>`), "Nothing waiting. Forwarded events that need a look appear here.");
      }

      document.getElementById("dash-unmatched").innerHTML = dashTable(
        ["Received", "From", { label: "Amount", right: true }, "Message", "Reason", showClosedUnmatched ? "Status" : ""],
        (d.unmatched || []).map(u => u.status && u.status !== "open" ? `<tr class="od-row-closed">
          <td class="od-nowrap">${fmtCentral(u.event_time)}</td>
          <td>${playerLink(u.sender_id, u.sender_name)}</td>
          <td class="od-r od-num od-strong od-nowrap">${esc(u.qty ?? "?")}x ${esc(u.item)}</td>
          <td class="od-mono" title="${esc(u.raw_text)}">${esc(u.message || "(none)")}</td>
          <td class="od-note">${esc(u.reason)}</td>
          <td>${odBadge(u.status.charAt(0).toUpperCase() + u.status.slice(1), { credited: "ok", refunded: "info", ignored: "mute" }[u.status] || "mute")}<div class="od-sub">${u.resolved_at ? "Closed " + esc(fmtCentral(u.resolved_at)) : ""}${u.resolved_via ? " · " + esc(u.resolved_via) : ""}</div>${u.note ? `<div class="od-sub">${esc(u.note)}</div>` : ""}</td>
        </tr>` : `<tr${u.id > (s.unmatched_seen_id || 0) ? ' class="od-row-new"' : ""}>
          <td class="od-nowrap">${fmtCentral(u.event_time)}</td>
          <td>${playerLink(u.sender_id, u.sender_name)}</td>
          <td class="od-r od-num od-strong od-nowrap">${esc(u.qty ?? "?")}x ${esc(u.item)}</td>
          <td class="od-mono" title="${esc(u.raw_text)}">${esc(u.message || "(none)")}</td>
          <td class="od-note">${esc(u.reason)}</td>
          <td><div class="od-actions">${u.item && u.item.toLowerCase() === "xanax" && u.qty ? actBtn("Credit", ["creditUnmatched", u.id], "bg-sky-600 hover:bg-sky-500") : ""}${actBtn("Refunded", ["unmatchedAction", u.id, "refunded"], "bg-green-700 hover:bg-green-600")}${actBtn("Ignore", ["unmatchedAction", u.id, "ignored"], "bg-slate-600 hover:bg-slate-500")}</div></td>
        </tr>`), "Nothing waiting. Payments that don't match a policy appear here.");

      document.getElementById("dash-refunds").innerHTML = dashTable(
        ["Policy", "Player", { label: "Xanax", right: true }, "Paid", "Reason", ""],
        (d.refunds || []).map(r => `<tr>
          <td>${polCell(policyDisplayName(r.policy_type), r.policy_id)}</td>
          <td>${playerLink(r.player_id, r.player_name)}</td>
          <td class="od-r od-num od-strong">${esc(r.premium)}</td>
          <td class="od-nowrap">${fmtCentral(r.paid_at)}</td>
          <td class="od-note">${esc(r.reason || "")}</td>
          <td><div class="od-actions">${actBtn("Mark refunded", ["refundAction", r.policy_id], "bg-green-700 hover:bg-green-600")}</div></td>
        </tr>`), "Nothing waiting. Rejected paid policies that need a refund appear here.");

      document.getElementById("dash-pending").innerHTML = dashTable(
        ["Policy", "Player", { label: "Xanax", right: true }, "Message", "Pay by"],
        (d.pending_payments || []).map(p => `<tr>
          <td>${polCell(policyDisplayName(p.policy_type), p.policy_id)}</td>
          <td>${playerLink(p.player_id, p.player_name)}</td>
          <td class="od-r od-num od-strong">${esc(p.premium)}</td>
          <td class="od-mono">${esc(p.message)}</td>
          <td class="od-nowrap">${fmtCentral(p.expires_at)}</td>
        </tr>`), "No pending payments.");

      document.getElementById("dash-overdoses").innerHTML = dashTable(
        ["Detected", "Player", { label: "OD #", right: true }, "Drug", "Outcome", "Claim", "Note"],
        (d.overdoses || []).map(o => `<tr>
          <td class="od-nowrap">${fmtCentral(o.detected_at)}</td>
          <td>${playerLink(o.player_id, o.player_name)}</td>
          <td class="od-r od-num">${esc(o.od_count)}</td>
          <td>${esc(o.drug || "?")}</td>
          <td>${odBadge(String(o.outcome || "").replace(/_/g, " "), OD_OUTCOME_TONE[o.outcome] || "mute")}</td>
          <td class="od-num">${o.claim_id ? `<span class="od-id">#${esc(o.claim_id)}</span>` : "—"}</td>
          <td class="od-note">${esc(o.note || "")}</td>
        </tr>`), "No overdoses detected yet.");

      // OIB-142: Owner Dashboard Policies "Doses" column. Happy Jump covers 4 Xanax + 1 Ecstasy, so show both drugs.
      const policyDosesCell = p => {
        if (p.policy_type === "fulljump") {
          const part = (used, cap, drug) => {
            const c = Number(cap) > 0 ? Number(cap) : (drug === "Xanax" ? 4 : 1);
            const left = used == null ? "—" : esc(Math.max(0, c - Number(used)));
            return `${used == null ? "—" : esc(used)} / ${esc(c)} ${drug} used (${left} left)`;
          };
          return `${part(p.hj_xanax_used, p.hj_xanax_cap, "Xanax")} · ${part(p.hj_ecstasy_used, p.hj_ecstasy_cap, "Ecstasy")}`;
        }
        return p.dose_cap ? `${p.doses_used == null ? "—" : esc(p.doses_used)} / ${esc(p.dose_cap)} used (${p.doses_remaining == null ? "—" : esc(p.doses_remaining)} left)` : "—";
      };
      const pols = (d.policiesPage && d.policiesPage.items) || [];
      document.getElementById("dash-policies").innerHTML = dashTable(
        ["Policy", "Player", "Type", { label: "Premium", right: true }, "Status", "Created", "Expiration", "Claims", "Doses", "ODX"],
        pols.map(p => `<tr>
          <td><span class="od-id">#${esc(p.id)}</span></td>
          <td>${playerLink(p.player_id, p.player_name)}${monitoredBadge(p)}</td>
          <td class="od-strong">${esc(policyDisplayName(p.policy_type))}${p.owner_manual ? ` <span class="od-badge od-b-orange">Manual</span>${p.multiplier ? ` <span class="od-sub">${esc(p.multiplier)}x</span>` : ""}${p.manual_note ? `<div class="od-sub">${esc(p.manual_note)}</div>` : ""}` : ""}</td>
          <td class="od-r od-num">${esc(p.premium)}</td>
          <td>${odBadge(p.status_label || p.status, OD_POLICY_TONE[p.status] || "mute")}${p.end_reason_label ? `<div class="od-sub">${esc(p.end_reason_label)}</div>` : ""}${p.manual_end_reason ? `<div class="od-sub">${esc(p.manual_end_reason)}</div>` : ""}${p.status === "active" && !p.refund_status ? `<div>${actBtn("End Coverage", ["endCoverage", Number(p.id)], "amber", "od-btn-xxs")}</div>` : ""}</td>
          <td class="od-nowrap">${fmtPolicyTs(p.created_at)}</td>
          <td class="od-nowrap">${fmtPolicyTs(p.expiration_at)}</td>
          <td class="od-num od-nowrap">${esc(p.claims_used)} / ${esc(p.max_claims)}</td>
          <td class="od-nowrap">${policyDosesCell(p)}</td>
          <td>${p.has_overdose_x ? odBadge(p.odx_source === "declared" ? "Declared" : (p.odx_source === "owner" ? "Owner set" : "Detected"), p.odx_source === "declared" ? "warn" : "info") : `<span class="od-sub">No</span>`}</td>
        </tr>`), "No policies match.");
      renderPager("dash-claims-page", d.claimsPage || { items: d.claims || [], total: (d.claims || []).length, limit: DASH_PAGE, offset: 0 }, "claims");
      if (typeof loadManualPolicyTypes === "function") loadManualPolicyTypes();
      renderPager("dash-policies-page", d.policiesPage || { items: [], total: 0, limit: DASH_PAGE, offset: 0 }, "policies");
      if (typeof loadReferralAdmin === "function") loadReferralAdmin();
      if (typeof odRenderAttention === "function") odRenderAttention(d);   // t289u
      if (typeof odPlaceTestimonials === "function") odPlaceTestimonials(dashTab);   // OIB-128
      if (typeof odSetTestimonialPending === "function" && d.testimonials_pending !== undefined) odSetTestimonialPending(d.testimonials_pending);   // OIB-128
      if (typeof loadTestimonialsAdmin === "function") loadTestimonialsAdmin();   // OIB-128: reviews load with the dashboard, not only in Settings
    }

    // t289u: owner dashboard section navigation, sales state and "needs attention" strip (display only).
    function odSyncSales() {
      ["od-sales-state", "od-sales-state-2"].forEach(id => {
        const el = document.getElementById(id);
        if (el) { el.textContent = salesOpen ? "ON" : "OFF (paused)"; el.setAttribute("data-state", salesOpen ? "on" : "off"); }
      });
      const b = document.getElementById("od-sales-btn");
      if (b) b.textContent = salesOpen ? "Pause sales" : "Resume sales";
    }
    function odGo(id) {   // kept for the links inside the dashboard; same behaviour as the section nav (t296u)
      const key = { "dash-reports": "reports", "dash-uw": "uw", "dash-settings": "settings", "od-sec-settings": "settings" }[id]
        || String(id || "").replace(/^od-sec-/, "");
      if (OD_NAV[key]) { odNav(key); return; }
      showDashTab("ops");
      if (id === "od-testimonials" && typeof odOpenPendingReviews === "function") odOpenPendingReviews();   // OIB-128
      const el = document.getElementById(id);
      if (!el) return;
      odNavLockUntil = Date.now() + 1200;
      const group = [["od-testimonials", "attention"], ["od-sec-unmatched", "attention"], ["od-sec-forwards", "attention"], ["od-sec-refunds", "attention"],
                     ["od-sec-pending", "payments"], ["od-sec-policies", "payments"], ["od-sec-overdoses", "payments"], ["owner-stats", "overview"]]
        .find(([tid]) => tid === id);
      if (group) odSetNavActive(group[1]);
      requestAnimationFrame(() => odScrollTo(el));
    }
    // t296u: section nav. Each item switches to its tab if needed, then scrolls so the target sits just below the sticky nav.
    const OD_NAV = {
      overview:  { tab: "ops", target: "od-sec-overview" },
      attention: { tab: "ops", target: "od-sec-attention" },
      claims:    { tab: "ops", target: "od-sec-claims" },
      payments:  { tab: "ops", target: "od-sec-payments" },
      referrals: { tab: "ops", target: "od-sec-referrals" },
      reports:   { tab: "reports", target: "dash-reports" },
      uw:        { tab: "uw", target: "dash-uw" },
      settings:  { tab: "settings", target: "od-sec-settings" },
    };
    let odNavActive = null, odNavLockUntil = 0, odNavSpyBound = false;
    function odNavOffset() {
      const nav = document.getElementById("od-secnav");
      return (nav ? Math.ceil(nav.getBoundingClientRect().height) : 0) + 12;
    }
    function odScrollTo(el) {
      const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const y = Math.max(0, Math.round(window.scrollY + el.getBoundingClientRect().top - odNavOffset()));
      window.scrollTo({ top: y, behavior: reduce ? "auto" : "smooth" });
    }
    function odSetNavActive(key) {
      odNavActive = key;
      document.querySelectorAll("#od-secnav button[data-od-nav]").forEach(b => {
        const on = b.getAttribute("data-od-nav") === key;
        b.classList.toggle("od-nav-active", on);
        if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
        if (on && b.parentElement.scrollWidth > b.parentElement.clientWidth) {   // keep the active pill visible on mobile
          const nav = b.parentElement, l = b.offsetLeft, r = l + b.offsetWidth;
          if (l < nav.scrollLeft) nav.scrollLeft = Math.max(0, l - 8);
          else if (r > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = r - nav.clientWidth + 8;
        }
      });
    }
    function odNav(key) {
      const item = OD_NAV[key];
      if (!item) return;
      showDashTab(item.tab);
      const el = document.getElementById(item.target);
      odSetNavActive(key);
      odNavLockUntil = Date.now() + 1200;   // ignore scroll-spy while the smooth scroll runs
      if (!el) return;
      requestAnimationFrame(() => odScrollTo(el));
      odBindNavSpy();
    }
    function odNavSpy() {
      if (Date.now() < odNavLockUntil) return;
      const dash = document.getElementById("owner-dashboard");
      if (!dash || dash.classList.contains("hidden")) return;
      if (dashTab === "reports" || dashTab === "uw" || dashTab === "settings") { odSetNavActive(dashTab); return; }
      const line = odNavOffset() + 24;
      let key = "overview";
      // [nav key, elements whose top marks the start of that area], in page order
      for (const [k, ids] of [["attention", ["od-sec-attention"]], ["claims", ["od-sec-claims", "od-sec-unmatched", "od-sec-forwards", "od-sec-refunds"]],
                              ["payments", ["od-sec-payments", "od-sec-pending", "od-sec-policies", "od-sec-overdoses"]], ["referrals", ["od-sec-referrals"]]]) {
        for (const id of ids) {
          const el = document.getElementById(id);
          if (el && el.offsetParent !== null && el.getBoundingClientRect().top <= line) key = k;
        }
      }
      const atBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      if (atBottom) {
        const ref = document.getElementById("od-sec-referrals");
        if (ref && ref.getBoundingClientRect().top < window.innerHeight) key = "referrals";
      }
      if (key !== odNavActive) odSetNavActive(key);
    }
    function odBindNavSpy() {
      if (odNavSpyBound) return;
      odNavSpyBound = true;
      let queued = false;
      const run = () => { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; odNavSpy(); }); };
      window.addEventListener("scroll", run, { passive: true });
      window.addEventListener("resize", run);
    }
    function odRenderAttention(d) {
      const box = document.getElementById("od-attention");
      if (!box) return;
      const s = d.summary || {};
      const claims = d.claims || [];
      const review = claims.filter(c => c.status === "needs_review").length;
      const toPay = claims.filter(c => c.status === "pending").length;
      const items = [
        ["Claims needing review", review, "od-sec-claims"],
        ["Claims to pay", toPay, "od-sec-claims"],
        ["Unmatched payments", (d.unmatched || []).filter(u => !u.status || u.status === "open").length, "od-sec-unmatched"],
        ["Forwarded events", (d.forwards || []).length, "od-sec-forwards"],
        ["Refunds owed", (d.refunds || []).length, "od-sec-refunds"],
        ["Happy Jump refunds", Number(d.hj_refunds_eligible || 0), "od-sec-hj-refunds"],
        ["Pending reviews", Number(d.testimonials_pending || 0), "od-testimonials"],   // OIB-128
      ];
      const total = items.reduce((a, x) => a + x[1], 0);
      box.innerHTML = (total ? "" : `<p class="od-att-clear">Nothing needs your attention right now.</p>`)
        + items.map(([label, n, target]) => `<button type="button" class="od-att" data-hot="${n > 0}" data-click="odGo" data-args='["${target}"]'><span class="od-att-num">${esc(n)}</span><span class="od-att-label">${esc(label)}</span></button>`).join("");
      const nav = document.getElementById("od-nav-attention");
      if (nav) { nav.hidden = !total; nav.textContent = String(total); }
      odSyncSales();
    }

    async function claimAction(id, action, extra) {
      let body = {};
      if (action === "reject" || action === "deny") {
        const reason = prompt(`Reason for denying claim #${id}:`);
        if (!reason) return;
        if (!confirm(`Deny claim #${id}? Reason: ${reason}`)) return;   // t289u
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
        if (extra === "stackcat") {
          const tier = prompt("Tier 1-4 (which Xanax in the stack caused the OD). Leave empty to keep the detected tier:", "");
          if (tier === null) return;
          if (tier.trim()) body.tier = tier.trim();
        }
      } else if (action === "paid") {
        const msg = (extra && extra.getAttribute) ? (extra.getAttribute("data-confirm") || "") : (extra || "");
        if (!confirm(msg || `Did you send the payout for claim #${id}?`)) return;
      }
      await dashAct(`/api/admin/claims/${id}/${action}`, body);
    }

    async function unmatchedAction(id, action) {
      const note = prompt(action === "refunded" ? "Note (optional):" : "Why ignore? (optional):", "");
      if (note === null) return;
      if (!confirm(action === "refunded" ? `Mark unmatched payment #${id} as refunded? Only do this after you sent it back in Torn.` : `Ignore unmatched payment #${id}? It will be closed without action.`)) return;   // t289u
      await dashAct(`/api/admin/unmatched/${id}/${action}`, { note });
    }

    // t245u: credit an open unmatched payment to one of the sender's pending policies, or create the policy from the payment.
    async function creditUnmatched(id) {
      let o;
      try { o = await adminFetch(`/api/admin/unmatched/${id}/credit-options`); }
      catch (e) { document.getElementById("dash-message").textContent = "Could not reach the server."; return; }
      if (!o || o.error) { document.getElementById("dash-message").textContent = (o && o.error) || "Could not load the options."; return; }
      const choices = [];
      const lines = [`Credit unmatched payment #${id}: ${o.qty}x ${o.item} from ${o.sender_name || "?"}${o.sender_id ? " [" + o.sender_id + "]" : ""}, message ${o.message || "(none)"}.`, ""];
      (o.policies || []).forEach(p => {
        if (p.blocked) { lines.push(`   Policy #${p.policy_id} ${p.label || p.policy_type} (${p.premium} Xanax): cannot be activated - ${p.blocked}`); return; }
        choices.push({ policy_id: p.policy_id, warnings: p.warnings || [] });
        lines.push(`${choices.length}) Activate policy #${p.policy_id} ${p.label || p.policy_type}, ${p.premium} Xanax (${p.status})`);
      });
      if (o.create) {
        choices.push({ create: true, warnings: o.create.warnings || [] });
        lines.push(`${choices.length}) Create a ${o.create.label || o.create.policy_type} policy for ${o.create.premium} Xanax from this payment`);
      } else if (o.create_unavailable) {
        lines.push(`   New policy: not available - ${o.create_unavailable}`);
      }
      // Owner-chosen policy type, e.g. for Xanax received with no message (after confirming with the customer).
      const autoType = o.create ? o.create.policy_type : null;
      (o.assign_types || []).forEach(t => {
        if (t.policy_type === autoType) return;
        if (t.blocked) { lines.push(`   Assign to ${t.label || t.policy_type}: cannot be created - ${t.blocked}`); return; }
        choices.push({ create: true, policy_type: t.policy_type, warnings: [`Assign this payment to a new ${t.label || t.policy_type} policy (${t.premium} Xanax). Only do this after confirming with the customer which policy they meant.`] });
        lines.push(`${choices.length}) Assign to a new ${t.label || t.policy_type} policy (${t.premium} Xanax)`);
      });
      if (!choices.length) { alert(lines.join("\n") + "\n\nNothing to credit this payment to yet. Ask the player to register the policy, or use Refunded / Ignore."); return; }
      lines.push("", "Enter the number to credit (Cancel to stop):");
      const pick = prompt(lines.join("\n"), "1");
      if (pick === null) return;
      const ch = choices[parseInt(pick, 10) - 1];
      if (!ch) { document.getElementById("dash-message").textContent = "No such option."; return; }
      const warn = (ch.warnings || []).map(w => "- " + w).join("\n");
      if (ch.create || warn) {
        if (!confirm((ch.create ? "Create the policy and credit this payment?" : "Credit this payment?") + (warn ? "\n\n" + warn : "") + "\n\nThe policy becomes active now.")) return;
      }
      const note = prompt("Note (optional):", "");
      if (note === null) return;
      await dashAct(`/api/admin/unmatched/${id}/credit`, ch.create ? (ch.policy_type ? { create: true, policy_type: ch.policy_type, confirm: true, note } : { create: true, confirm: true, note }) : { policy_id: ch.policy_id, confirm: true, note });
    }

    function toggleClosedUnmatched(on) { showClosedUnmatched = !!on; loadDashboard(); }

    // OIB-138: review forwarded events needing attention (File claim / Duplicate / Dismiss).
    function toggleClosedForwards(on) { showClosedForwards = !!on; loadDashboard(); }
    async function forwardResolve(id, action) {
      const note = prompt(action === "duplicate" ? "Why is this a duplicate? (optional):" : "Why dismiss? (optional):", "");
      if (note === null) return;
      if (!confirm(action === "duplicate" ? `Mark forwarded event #${id} as a duplicate? It will be closed and leave this list.` : `Dismiss forwarded event #${id}? It will be closed without filing a claim.`)) return;
      await dashAct(`/api/admin/forwards/${id}/${action}`, { note });
    }
    async function forwardFileClaim(id, policyId) {
      const pick = prompt(`File the claim for forwarded event #${id} by hand. Policy #:`, policyId ? String(policyId) : "");
      if (pick === null) return;
      const pid = String(pick).trim().replace(/^#/, "");
      if (!/^\d+$/.test(pid)) { document.getElementById("dash-message").textContent = "Enter a policy number."; return; }
      const note = prompt("Note (optional):", "");
      if (note === null) return;
      if (!confirm(`File a claim by hand for forwarded event #${id} on policy #${pid}?`)) return;
      await dashAct(`/api/admin/forwards/${id}/file_claim`, { policy_id: Number(pid), note });
    }
    async function markUnmatchedSeen() { await dashAct("/api/admin/unmatched/seen", {}); }

    // t478u: first-time free Happy Jump refunds vs repeat-customer Happy Jump policies (owner dashboard only)
    function hjCustomerTrackingText(t) {
      if (!t) return "";
      const f = t.first_time_refunds || {};
      const rc = t.repeat_customers || {};
      const lg = rc.legacy_refund_rows || {};
      return " · First-time customer free Happy Jump refunds: " + (f.eligible || 0) + " eligible (" + (f.eligible_xanax || 0) + " Xanax) · " +
        (f.paid || 0) + " paid (" + (f.paid_xanax || 0) + " Xanax)" +
        " · Repeat-customer Happy Jump policies (not eligible for the refund): " + (rc.happy_jump_policies || 0) +
        ((lg.total || 0) ? " · Repeat-customer refund rows from before this rule: " + lg.total + " (" + (lg.eligible || 0) + " eligible, " + (lg.paid || 0) + " paid, " + (lg.voided || 0) + " voided)" : "");
    }

    // t368u: Happy Jump Refunds (owner dashboard only)
    async function loadHjRefunds() {
      if (!adminToken) return;
      const sel = document.getElementById("hj-refund-filter");
      const status = sel ? sel.value : "eligible";
      const box = document.getElementById("dash-hj-refunds");
      if (!box) return;
      try {
        const d = await adminFetch("/api/admin/refunds?status=" + encodeURIComponent(status));
        if (d.error) { document.getElementById("dash-hj-refunds-message").textContent = d.error; return; }
        const rows = d.refunds || [];
        const cnt = document.getElementById("dash-hj-refunds-count"); if (cnt) cnt.textContent = String(rows.length);
        const c = d.counts || {};
        document.getElementById("dash-hj-refunds-summary").textContent =
          "Eligible: " + (c.eligible || 0) + " (" + (d.eligible_xanax_owed || 0) + " Xanax owed) · Paid: " + (c.paid || 0) + " · Voided: " + (c.voided || 0) + hjCustomerTrackingText(d.customer_tracking);
        const claimLabel = s => s === "rejected" ? "denied" : s === "pending" ? "to pay" : s === "needs_review" ? "needs review" : s;
        box.innerHTML = dashTable(
          ["Refund", "Player", "Policy", { label: "Xanax", right: true }, "Eligible since", "Claim", "Status", ""],
          rows.map(r => "<tr>" +
            "<td>#" + esc(r.id) + "</td>" +
            "<td>" + playerLink(r.player_id, r.player_name) + (r.customer_type ? " <span class=\"od-badge od-b-" + (r.first_time_customer ? "ok" : "warn") + "\" title=\"" + esc(r.first_time_customer ? "First-time customer" : "Repeat customer: " + (r.prior_policy_count || 0) + " earlier paid " + ((r.prior_policy_count || 0) === 1 ? "policy" : "policies")) + "\">" + esc(r.customer_type_label || (r.first_time_customer ? "First-time" : "Repeat customer")) + "</span>" : "") + "</td>" +
            "<td>ID " + esc(r.policy_id) + "</td>" +
            "<td class=\"od-r od-num od-strong\">" + esc(r.amount_xanax) + "</td>" +
            "<td class=\"od-nowrap\">" + fmtCentral(r.created_at) + "</td>" +
            "<td>" + (r.has_claim ? esc((r.claim_statuses || []).map(claimLabel).join(", ")) : "No claim") + "</td>" +
            "<td>" + esc(r.status) + (r.note ? "<div class=\"od-sub\">" + esc(r.note) + "</div>" : "") + (r.limit_note ? "<div class=\"od-sub\">" + esc(r.limit_note) + "</div>" : "") + "</td>" +
            "<td><div class=\"od-actions\">" + (r.status === "eligible" ? actBtn("Mark Paid", ["hjRefundAction", r.id, "pay"], "bg-green-700 hover:bg-green-600") + actBtn("Void", ["hjRefundAction", r.id, "void"], "bg-slate-600 hover:bg-slate-500") : "") + "</div></td>" +
          "</tr>"), "No Happy Jump refunds in this view.");
      } catch (e) {
        document.getElementById("dash-hj-refunds-message").textContent = "Could not reach the server.";
      }
    }

    async function hjRefundAction(refundId, action) {
      const verb = action === "pay" ? "Mark this Happy Jump refund as paid? Only do this after you sent the Xanax in Torn." : "Void this Happy Jump refund?";
      if (!confirm(verb)) return;
      const note = prompt("Optional note:") || "";
      try {
        const d = await adminFetch("/api/admin/refunds/" + refundId + "/" + action, { note });
        document.getElementById("dash-hj-refunds-message").textContent = d.message || d.error || "";
      } catch (e) {
        document.getElementById("dash-hj-refunds-message").textContent = "Could not reach the server.";
      }
      loadDashboard();
    }

    async function sweepHjRefunds() {
      try {
        const d = await adminFetch("/api/admin/refunds/sweep", {});
        document.getElementById("dash-hj-refunds-message").textContent = d.message || d.error || "";
      } catch (e) {
        document.getElementById("dash-hj-refunds-message").textContent = "Could not reach the server.";
      }
      loadDashboard();
    }

    async function refundAction(policyId) {
      if (!confirm(`Mark policy #${policyId} as refunded?`)) return;
      await dashAct(`/api/admin/refunds/${policyId}/refunded`, {});
    }

    async function checkNow() {
      await dashAct("/api/admin/check-now", {});
      setTimeout(loadDashboard, 5000);
    }

    // t428u: owner ends coverage on an active policy by hand (external verification of a successful dose / jump / period).
    async function endCoverage(id) {
      const reason = prompt(`End coverage on policy #${id} now? Optional reason (for example: successful jump verified):`, "");
      if (reason === null) return;
      if (!confirm(`End coverage on policy #${id} now? This cannot be undone.`)) return;
      await dashAct(`/api/admin/policies/${id}/end-coverage`, { reason: reason.trim() });
    }

    async function dashAct(path, body) {
      try {
        let data = await adminFetch(path, body);
        // t327u: an approve payout far above the policy's payout needs an explicit second confirmation
        if (data && data.error && body && !body.force_override && String(data.error).includes("force_override")
            && confirm(data.error.split(" If that")[0] + "\n\nSend this payout anyway?")) {
          data = await adminFetch(path, Object.assign({}, body, { force_override: true }));
        }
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
    apiDiv.className = "od-keyrow mt-6 flex flex-col md:flex-row gap-2 justify-center items-stretch md:items-center";
    apiDiv.innerHTML = `
      <input id="api-key" type="password" autocomplete="off" spellcheck="false" autocapitalize="off" placeholder="Enter your Public or Custom API Key" aria-label="Enter your Public or Custom API Key" class="od-keyinput px-4 py-2 rounded-lg bg-slate-800 border border-slate-600 text-sm w-full md:w-64 text-slate-100">
      <button data-click="validateApi" class="od-keybtn bg-sky-600 hover:bg-sky-500 text-white font-bold py-2 px-5 rounded-lg btn whitespace-nowrap">Validate API</button>
      <a id="create-key" href="https://www.torn.com/preferences.php#tab=api?step=addNewKey&amp;title=Torn%20OD%20Insurance&amp;user=basic,profile,perks" target="_blank" rel="noopener noreferrer" class="od-keybtn od-keybtn-secondary px-4 py-2 rounded-lg border border-sky-400 text-sky-200 hover:bg-slate-700 text-sm font-bold btn whitespace-nowrap">Create a key for OD Insurance</a>
    `;
    // t231u privacy note removed: the key row keeps its own mt-6 top spacing
    header.appendChild(apiDiv);
    // t258u: buy without a Custom API Key by entering the Torn player ID
    const idDiv = document.createElement("div");
    idDiv.id = "player-id-row";
    idDiv.className = "od-keyrow mt-3 flex flex-col md:flex-row gap-2 justify-center items-stretch md:items-center";
    idDiv.innerHTML = `
      <input id="player-id-input" type="text" inputmode="numeric" placeholder="Or enter your Torn player ID" aria-label="Or enter your Torn player ID" class="od-keyinput px-4 py-2 rounded-lg bg-slate-800 border border-slate-600 text-sm w-full md:w-64 text-slate-100">
      <button type="button" data-click="usePlayerId" class="od-keybtn od-keybtn-secondary px-4 py-2 rounded-lg border border-sky-400 text-sky-200 hover:bg-sky-900/40 font-bold btn whitespace-nowrap">Continue without a key</button>
    `;
    header.appendChild(idDiv);
    bindApiKeySync();

    const ownerDiv = document.createElement("div");
    ownerDiv.id = "owner-controls";
    ownerDiv.className = "hidden mt-3 flex justify-center items-center gap-2 text-sm text-slate-300";
    ownerDiv.innerHTML = `
      <span class="od-owner-pill">
        <svg class="od-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/></svg>
        <span>Owner</span>
        <button id="sales-toggle" data-click="toggleSales" data-state="on" class="od-sales-toggle btn" title="Pause or resume sales">Sales: ON</button>
      </span>
    `;
    header.appendChild(ownerDiv);
    loadSalesStatus();
    ["report-name", "report-period", "flt-q", "flt-type", "flt-pstatus", "flt-cstatus", "flt-datefield", "flt-from", "flt-to"].forEach(id => {
      const el = document.getElementById(id);
      if (el) { el.addEventListener("change", reportSelectionChanged); el.addEventListener("input", reportSelectionChanged); }
    });   // t305u

    // ---------------------------------------------------------------- t172u: TCP&C Referral Partners
    // Amounts arrive as integer hundredths of a Xanax; shown as e.g. 1.24 Xanax (integer math only).
    function fmtHundredths(h) {
      h = Math.trunc(Number(h) || 0);
      const sign = h < 0 ? "-" : "";
      h = Math.abs(h);
      return sign + Math.floor(h / 100) + "." + String(h % 100).padStart(2, "0");
    }
    function pendingReferralCode() {
      try { return localStorage.getItem("referralCode") || null; } catch (e) { return null; }
    }
    const REF_VISITOR_NOTICE = "You arrived through a referral link. The referral program needs a Public or Custom API Key. Validate your Public or Custom API Key above to apply it.";
    (function captureReferral() {   // ?ref=CODE is kept until the next key validation sends it to the server
      try {
        const code = new URLSearchParams(window.location.search).get("ref");
        if (code && /^[A-Za-z0-9]{1,16}$/.test(code)) localStorage.setItem("referralCode", code.toUpperCase());
      } catch (e) {}
    })();
    (function referralLinkVisitorNotice() {   // t180u: visitors arriving through a referral link see the notice before they validate
      try {
        const code = pendingReferralCode();
        const el = document.getElementById("referral-notice");
        if (code && el) {
          el.textContent = REF_VISITOR_NOTICE;
          el.className = "text-amber-300 text-sm mb-3 mx-auto";
        }
      } catch (e) {}
    })();
    function handleReferralResult(r) {
      const el = document.getElementById("referral-notice");
      if (r.status !== "enrollment_paused") { try { localStorage.removeItem("referralCode"); } catch (e) {} }
      if (!el) return;
      el.textContent = r.status === "recorded" ? "Referral link applied. Welcome to TCP&C!" : (r.message || "");
      el.className = (r.status === "recorded" ? "text-green-400" : "text-amber-300") + " text-sm mb-3 mx-auto";
    }
    // t423u: customer coverage lookup by Torn ID (GET /api/coverage/<id>). All text is escaped; times use fmtTime (DD/MM/YY HH:MM TCT).
    let coverageLookupBusy = false;
    async function checkCoverage() {
      const input = document.getElementById("coverage-torn-id");
      const out = document.getElementById("coverage-lookup-result");
      if (!input || !out || coverageLookupBusy) return;
      const id = String(input.value || "").trim();
      const say = (html, bad) => { out.innerHTML = `<p class="${bad ? "text-amber-300" : "text-slate-300"}">${html}</p>`; };
      if (!/^[0-9]{1,10}$/.test(id) || Number(id) <= 0) { say("Please enter a valid Torn ID (numbers only).", true); return; }
      coverageLookupBusy = true;
      say("Checking coverage…", false);
      try {
        const res = await fetch(`${API_BASE}/api/coverage/${encodeURIComponent(id)}`);
        const d = await res.json().catch(() => ({}));
        if (!res.ok) { say(esc(d.error || "Could not check coverage. Please try again."), true); return; }
        const left = t => { const s = Number(t) - Math.floor(Date.now() / 1000); if (!(s > 0)) return "ended"; const dd = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60); return dd ? `${dd}d ${hh}h left` : hh ? `${hh}h ${mm}m left` : `${mm}m left`; };
        const nth = ["1st", "2nd", "3rd", "4th"];
        const drugName = d => ({ xanax: "Xanax", ecstasy: "Ecstasy", vicodin: "Vicodin", lsd: "LSD" })[d] || d;
        const coveragePayoutLines = p => {
          const list = Array.isArray(p.payouts) ? p.payouts : [];
          if (!list.length) return [];
          const pair = x => "Standard: " + esc(x.standard) + " Xanax / ODX: " + esc(x.odx) + " Xanax";
          if (list.some(x => x.tier)) return ["Payout depends on which Xanax in your stack caused the OD:"].concat(list.map(x => (nth[(Number(x.tier) || 1) - 1] || esc(x.tier)) + " Xanax: " + pair(x)));
          if (list.length > 1) return ["Claim Payout:"].concat(list.map(x => "If you OD on " + esc(drugName(x.drug)) + ": " + pair(x)));
          return ["Claim Payout: " + pair(list[0])];
        };
        const name = p => `${esc(p.policy)}${Number(p.multiplier) > 1 ? ` (${esc(p.multiplier)}x)` : ""}`;
        const row = (p, lines, tone) => `<div class="border border-slate-700 rounded-lg p-3 mb-2 bg-slate-800"><p class="font-semibold text-white">${name(p)} <span class="text-xs font-bold px-2 py-0.5 rounded-full border ${tone}">${esc(p.status_label)}</span></p>${lines.map(l => `<p class="text-slate-300 mt-1">${l}</p>`).join("")}</div>`;
        let html = `<p class="font-semibold mb-2 ${d.covered ? "text-green-400" : "text-slate-200"}">${d.covered ? `Torn ID ${esc(d.torn_id)}: coverage is active.` : `Torn ID ${esc(d.torn_id)}: no active coverage found.`}</p>`;
        for (const p of d.active || []) {
          const lines = [`Coverage: ${esc(fmtTime(p.starts_at))} to ${esc(fmtTime(p.ends_at))} (${esc(left(p.ends_at))})`,
                         `Claims: ${esc(p.claims_used)} used / ${esc(p.max_claims)} (${esc(p.claims_left)} left)`];
          if (p.dose_cap) lines.push(`Doses: ${p.doses_used == null ? "—" : esc(p.doses_used)} / ${esc(p.dose_cap)} used`);
          lines.push(...coveragePayoutLines(p));
          html += row(p, lines, "border-slate-600 bg-slate-800 text-green-400");
        }
        for (const p of d.pending || []) {
          html += row(p, [`Registered ${esc(fmtTime(p.registered_at))}. Pay by ${esc(fmtTime(p.pay_by))} with ${esc(p.premium)} Xanax. Coverage starts immediately upon receipt of your Xanax.`], "border-slate-600 bg-slate-800 text-amber-200");
        }
        for (const p of d.recent || []) {
          html += row(p, [`Ended ${esc(fmtTime(p.ends_at))}`], "border-slate-600 bg-slate-800 text-slate-300");
        }
        if (!(d.active || []).length && !(d.pending || []).length && !(d.recent || []).length) html += `<p class="text-slate-400">No active or pending policies were found for this Torn ID.</p>`;
        out.innerHTML = html;
      } catch (e) {
        say("Could not check coverage. Please try again.", true);
      } finally {
        coverageLookupBusy = false;
      }
    }


    const REF_STATUS_LABELS = { queued: "Queued", paid: "Paid", void: "Void", in_progress: "In progress" };
    // t179u: generic open/close for the collapsible content cards (visibility only: the content, and anything that renders into
    // it such as the policy history, stays in the DOM and keeps updating while closed).
    function setCollapsibleOpen(secId, open) {
      const btn = document.getElementById("toggle-" + secId);
      const body = document.getElementById(secId + "-body");
      if (!btn || !body) return false;
      btn.setAttribute("aria-expanded", String(!!open));
      body.hidden = !open;
      return true;
    }
    function toggleCollapsible(secId) {
      const btn = document.getElementById("toggle-" + secId);
      setCollapsibleOpen(secId, !(btn && btn.getAttribute("aria-expanded") === "true"));
    }
    (function openCollapsibleFromHash() {   // a direct link such as /#key-rules opens that card
      const id = (window.location.hash || "").slice(1);
      if (id && document.getElementById(id) && document.getElementById(id).classList.contains("collapsible-card")) {
        if (id === "referrals") return;
        setCollapsibleOpen(id, true);
      }
    })();

    // t176u/t179u: collapsible customer referral dashboard (closed by default). Only visibility changes: the component and its
    // live data rendering are untouched, so values are up to date whenever it is opened.
    let referralsOpen = false;
    function setReferralsOpen(open) {
      referralsOpen = !!open;
      const btn = document.getElementById("toggle-referrals");
      const body = document.getElementById("referral-collapse-body");
      if (btn && btn.setAttribute) btn.setAttribute("aria-expanded", String(referralsOpen));
      if (body) body.hidden = !referralsOpen;
    }
    function toggleReferrals() { setReferralsOpen(!referralsOpen); }

    // t175u: live data for the #tcpc-referrals component. /api/referral/dashboard returns exactly
    // { playerId, referringCustomer, referredCustomer } for the verified player only; /api/referral/me says whether that
    // player is an eligible referrer (genuine paid policy), so a link is only shown when it would actually work.
    async function loadReferrals() {
      const wrap = document.getElementById("referrals");
      if (!wrap) return;
      if (!currentApiKey) { showReferralPublicState(); return; }
      const post = path => fetch(`${API_BASE}${path}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: currentApiKey })
      });
      try {
        const [dres, mres] = await Promise.all([post("/api/referral/dashboard"), post("/api/referral/me")]);
        const data = await dres.json();
        const me = await mres.json();
        if (!dres.ok || !data || !data.playerId || typeof window.renderReferralDashboard !== "function") { showReferralPublicState(); return; }
        window.renderReferralDashboard(data);
        const input = document.getElementById("ref-personal-link");
        const copyBtn = document.getElementById("ref-copy-button");
        const canShare = !!(me && me.success && me.eligible);
        if (input && !canShare) {
          input.value = "";
          input.placeholder = "Your referral link appears after your first paid policy.";
        }
        if (copyBtn) copyBtn.hidden = !canShare;
        setReferralPublicNote(false);
      } catch (e) {
        showReferralPublicState();
      }
    }

    // t180u: public / placeholder state of the referral section (no validated key). Uses only the component's own ids and
    // DOM text setting; no request is made and no previous player's data stays on screen.
    const REF_PUBLIC_IDS_DASH = ["ref-total-customers", "ref-active-customers", "ref-commission-rate", "ref-qualifying-premiums",
                                 "ref-lifetime-earnings", "ref-paid-commissions", "ref-next-distribution", "ref-fractional-balance"];
    const REF_PUBLIC_NOTE = "The referral program needs a Public or Custom API Key. Validate your Public or Custom API Key above to see your referral link and earnings.";
    function setReferralPublicNote(on) {   // the note is the empty link field's placeholder
      const link = document.getElementById("ref-personal-link");
      if (link) link.placeholder = on ? REF_PUBLIC_NOTE : "";
    }
    function showReferralPublicState() {
      for (const id of REF_PUBLIC_IDS_DASH) { const el = document.getElementById(id); if (el) el.textContent = "\u2014"; }
      const link = document.getElementById("ref-personal-link");
      if (link) link.value = "";
      const copy = document.getElementById("ref-copy-button");
      if (copy) copy.hidden = true;
      const cs = document.getElementById("ref-copy-status");
      if (cs) cs.textContent = "";
      const referred = document.getElementById("referred-customer-section");
      if (referred) referred.hidden = true;
      // a result notice from an earlier key (e.g. "Referral link applied") must not stay on screen; a stored ?ref= link keeps its visitor notice
      const notice = document.getElementById("referral-notice");
      if (notice) {
        let stored = null;
        try { stored = pendingReferralCode(); } catch (e) {}
        if (stored) {
          notice.textContent = REF_VISITOR_NOTICE;
          notice.className = "text-amber-300 text-sm mb-3 mx-auto";
        } else {
          notice.textContent = "";
          notice.className = "hidden text-sm text-amber-300 mb-3";
        }
      }   // the personal welcome progress is only meaningful for a validated referred customer
      setReferralPublicNote(true);
    }
    showReferralPublicState();

    // Owner side (inside the hidden owner dashboard; owner-only endpoints).
    let refAdminSettings = null;
    const OD_REWARD_TONE = { queued: "warn", paid: "ok", void: "mute" };
    const OD_WELCOME_TONE = { queued: "warn", paid: "ok", void: "mute", in_progress: "info", not_started: "mute" };
    async function loadReferralAdmin() {
      if (!adminToken || !document.getElementById("dash-referrals")) return;
      try {
        const d = await adminFetch("/api/admin/referrals");
        if (d.error) { document.getElementById("ref-admin-status").textContent = d.error; return; }
        renderReferralAdmin(d);
      } catch (e) {
        document.getElementById("ref-admin-status").textContent = "Could not load referral data.";
      }
    }
    function renderReferralAdmin(d) {
      const m = d.metrics || {}, st = d.settings || {};
      refAdminSettings = st;
      const tg = document.getElementById("ref-enroll-toggle");
      tg.textContent = "Enrollment: " + (st.enrollment_switch ? "OPEN" : "PAUSED");
      tg.className = "od-btn od-btn-xs " + (st.enrollment_switch ? "od-btn-muted" : "od-btn-danger");
      const pe = document.getElementById("ref-pilot-end");
      if (pe && st.pilot_end && document.activeElement !== pe) pe.value = new Date((st.pilot_end - 1) * 1000).toISOString().slice(0, 10);
      document.getElementById("ref-admin-status").textContent =
        `Pilot ${fmtCentral(st.pilot_start)} → ${fmtCentral(st.pilot_end)}${st.pilot_over ? " (ended: new enrollment closed)" : ""}. ` +
        `Enrollment ${st.enrollment_open ? "open" : "closed"}. Last weekly payout run: ${fmtCentral(st.last_payout_run)}. Earned commissions are always honored.`;
      const pct = v => v == null ? "—" : v + "%";
      const tile = (label, value, sub, icon, tone) => `<div class="od-tile od-tone-${tone}"><p class="od-tile-label"><svg class="od-ico" aria-hidden="true"><use href="#od-i-${icon}"/></svg>${label}</p><p class="od-tile-num">${esc(value)}</p><p class="od-tile-sub">${esc(sub || "")}&nbsp;</p></div>`;
      document.getElementById("ref-admin-tiles").innerHTML = [
        tile("Referred / organic", `${m.referred_customers ?? 0} / ${m.organic_customers ?? 0}`, `${m.registered_referrals ?? 0} referral links used`, "users", "green"),
        tile("Acquisition cost", m.acquisition_cost == null ? "—" : m.acquisition_cost, `Xanax per referred customer (rewards ${m.rewards_total ?? "0.00"})`, "dollar", "amber"),
        tile("Underwriting margin", pct(m.underwriting_margin_pct), `after rewards ${pct(m.margin_after_rewards_pct)} · premium ${m.referred_premium_xanax ?? 0}`, "trend", "sky"),
        tile("90-day retention", pct(m.retention_90d_pct), `${m.retention_90d_retained ?? 0} of ${m.retention_90d_eligible ?? 0} bought again`, "refresh", "violet"),
        tile("Referred share", pct(m.referred_share_pct), `${m.new_referred_customers ?? 0} of ${m.new_customers_since_pilot ?? 0} new customers since pilot start`, "chart", "pink"),
        tile("Duplicate rewards", String(m.duplicate_rewards ?? 0), "should always be 0", "alert", (m.duplicate_rewards ? "red" : "slate")),
        tile("Payouts queued", String(m.queued_payouts ?? 0), `${m.queued_xanax ?? 0} Xanax to send`, "hourglass", "orange"),
        tile("Commission credited", m.commission_total ?? "0.00", `welcome rewards ${m.welcome_total ?? "0.00"} Xanax`, "claim", "green"),
      ].join("");
      const rows = d.referrals || [];
      const cnt = document.getElementById("dash-referrals-count"); if (cnt) cnt.textContent = String(rows.length);
      const pays = d.payouts || [];
      document.getElementById("dash-ref-payouts").innerHTML = dashTable(
        ["Txn", "Player", "Type", { label: "Xanax", right: true }, "Status", "Created", "Paid", ""],
        pays.map(r => `<tr>
          <td class="od-mono od-nowrap">${esc(r.txn_id)}</td>
          <td>${playerLink(r.player_id, r.player_name)}</td>
          <td>${r.kind === "welcome" ? "Welcome reward" : "Commission"}</td>
          <td class="od-r od-num od-strong">${esc(r.amount_xanax)}</td>
          <td>${odBadge(REF_STATUS_LABELS[r.status] || r.status, OD_REWARD_TONE[r.status] || "mute")}</td>
          <td class="od-nowrap">${fmtCentral(r.created_at)}</td>
          <td class="od-nowrap">${fmtCentral(r.paid_at)}</td>
          <td><div class="od-actions">${r.status === "queued" ? actBtn("Mark paid", ["refRewardAction", Number(r.id), "paid", r.txn_id, Number(r.amount_xanax)], "bg-green-700 hover:bg-green-600") + actBtn("Void", ["refRewardAction", Number(r.id), "void", r.txn_id, Number(r.amount_xanax)], "bg-red-800 hover:bg-red-700") : ""}</div></td>
        </tr>`), "No referral payouts yet.");
      document.getElementById("dash-referrals").innerHTML = dashTable(
        ["Referring", "Referred", "Registered", "First paid", "Expires", { label: "Qualifying", right: true }, "Welcome", { label: "Commission", right: true }, { label: "Claims", right: true }, { label: "Net profit", right: true }],
        rows.map(r => `<tr>
          <td>${playerLink(r.referring_id, r.referring_name)}</td>
          <td>${playerLink(r.referred_id, r.referred_name)}<div class="od-sub">${odBadge(r.status, r.status === "active" ? "ok" : (r.status === "expired" ? "mute" : "info"))}</div></td>
          <td class="od-nowrap">${fmtCentral(r.registered_at)}</td>
          <td class="od-nowrap">${fmtCentral(r.first_paid_at)}</td>
          <td class="od-nowrap">${fmtCentral(r.expires_at)}</td>
          <td class="od-r od-num">${esc(r.qualifying_premium)}<div class="od-sub">of ${esc(r.premium_total)} sold</div></td>
          <td>${odBadge(REF_STATUS_LABELS[r.welcome_status] || String(r.welcome_status).replace(/_/g, " "), OD_WELCOME_TONE[r.welcome_status] || "mute")}</td>
          <td class="od-r od-num od-strong">${esc(r.commission)}</td>
          <td class="od-r od-num">${esc(r.claims)}<div class="od-sub">${esc(r.claims_paid_xanax)} paid</div></td>
          <td class="od-r od-num od-strong">${esc(r.net_profit)}</td>
        </tr>`), "No referred customers yet.");
    }
    async function refRewardAction(id, action, txn, amount) {
      const q = action === "paid" ? `Did you send ${amount} Xanax for ${txn} in Torn?` : `Void ${txn}? A voided commission payout goes back into the referrer's balance; a voided welcome reward is not re-issued.`;
      if (!confirm(q)) return;
      await dashAct(`/api/admin/referrals/rewards/${id}/${action}`, {});
    }
    async function refRunPayouts() {
      await dashAct("/api/admin/referrals/run-payouts", {});
    }
    async function refToggleEnrollment() {
      const open = !(refAdminSettings && refAdminSettings.enrollment_switch);
      await dashAct("/api/admin/referrals/settings", { enrollment_open: open });
    }
    async function refSetPilotEnd(ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      const v = (document.getElementById("ref-pilot-end") || {}).value;
      if (!v) { document.getElementById("dash-message").textContent = "Pick a pilot end date."; return; }
      await dashAct("/api/admin/referrals/settings", { pilot_end: v });
    }

    // t163u / t165u: quick navigation. The pills are real anchors (they work without JS); this adds smooth scrolling and,
    // for a Policies pill, a brief highlight on the whole policy-type section panel. It never selects or expands a card.
    (function quickNav() {
      const nav = document.getElementById("quick-nav");
      if (!nav) return;
      nav.addEventListener("click", ev => {
        const a = ev.target && ev.target.closest ? ev.target.closest("a.quicknav-pill") : null;
        if (!a) return;
        const id = (a.getAttribute("href") || "").slice(1);
        const isPolicy = a.hasAttribute("data-quicknav-section");
        const target = document.getElementById(id) || (isPolicy ? document.getElementById("policy-cards") : null);
        if (!target) return;
        ev.preventDefault();
        // t170u / t171u: a Policy Types pill opens "Select Your Policy" first, then its (collapsed-by-default) group, then scrolls to it and flashes it.
        if (isPolicy && typeof setBuyPolicyOpen === "function") setBuyPolicyOpen(true, false);
        if (isPolicy && typeof setSectionOpen === "function" && id.indexOf("section-") === 0) { setSectionOpen(id.slice(8), true); openCategoryOfferings(id.slice(8)); }   // t405u
        // t176u: the Referrals pill opens the (collapsed-by-default) referral dashboard, then scrolls to it and flashes it.
        const isReferrals = id === "referrals";
        if (isReferrals && typeof setReferralsOpen === "function") setReferralsOpen(true);
        // t179u: Policy History / Key Rules / Customer Bonuses pills open their (closed-by-default) card first, then scroll and flash it.
        const isCollapsible = !isReferrals && !isPolicy && target.classList && target.classList.contains("collapsible-card");
        if (isCollapsible && typeof setCollapsibleOpen === "function") setCollapsibleOpen(id, true);
        const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
        if (history.replaceState) history.replaceState(null, "", "#" + id);
        if ((isPolicy && target.id === id) || isReferrals || isCollapsible) {
          const flashEl = isReferrals ? (document.getElementById("referral-collapse") || target) : target;
          flashEl.classList.remove("quicknav-flash");
          void flashEl.offsetWidth;  // restart the animation if the same pill is clicked twice
          flashEl.classList.add("quicknav-flash");
          setTimeout(() => flashEl.classList.remove("quicknav-flash"), 2000);
        }
      });
    })();
  
    // t313u: "Railway access" - choose which server the page talks to (owner-only card; also shown at the top on
    // localhost / 127.0.0.1 or with ?dev=1 so it can be switched before logging in). The choice is saved in this browser.
    (function apiAccessBox() {   // own scope: its names stay out of the page and of the test sandboxes
    const API_PRESETS = [["Local", "http://localhost:5000"], ["Railway", "https://od-insurance-production.up.railway.app"]];
    function apiAccessMarkup(where) {
      const id = n => "api-" + n + "-" + where;
      return `<div class="ods-0085b3e9 od-card" data-api-access="${where}">
        <div class="od-card-head"><svg class="od-ico" aria-hidden="true"><use href="#od-i-shield"/></svg><h3>Railway access</h3><span class="od-card-note">API address used by this page</span></div>
        <div class="od-card-body">
          <p class="od-help">Current API address: <b id="api-current-${where}"></b> <span id="api-source-${where}" class="od-card-note"></span></p>
          <div class="flex flex-wrap items-center gap-2 mt-2">
            ${API_PRESETS.map(([label, url]) => `<button type="button" class="od-btn od-btn-muted od-btn-xs" data-api-preset="${url}" data-click="apiAccessPreset" data-args='["${where}", "${url}"]'>${label}: ${url}</button>`).join("")}
            <button type="button" class="od-btn od-btn-muted od-btn-xs" data-click="apiAccessReset" data-args='["${where}"]'>Reset to this site</button>
          </div>
          <div class="flex flex-wrap items-end gap-2 mt-2">
            <label class="ods-0f4e41b0 od-label">Manual override
              <input id="api-input-${where}" type="url" class="od-input" placeholder="https://…" autocomplete="off" spellcheck="false">
            </label>
            <button type="button" class="od-btn od-btn-primary" data-click="apiAccessSave" data-args='["${where}"]'>Save</button>
            <button type="button" class="od-btn od-btn-muted" data-click="apiAccessTest" data-args='["${where}"]'>Test Connection</button>
          </div>
          <p class="od-help mt-2" id="api-result-${where}" aria-live="polite"></p>
          <p class="od-help">Saved in this browser only. Saving reloads the page, and every request then goes to the chosen address. Another server has its own owner login, so validate your key again after switching. An https page cannot reach an http:// address such as http://localhost:5000.</p>
        </div>
      </div>`;
    }
    function apiAccessShow(where) {
      const box = document.getElementById(where === "top" ? "api-access-top" : "api-access-settings");
      if (!box) return;
      if (!box.querySelector("[data-api-access]")) box.innerHTML = apiAccessMarkup(where);
      const saved = apiBaseSaved();
      const cur = document.getElementById(`api-current-${where}`);
      if (cur) cur.textContent = API_BASE_ACTIVE;
      const src = document.getElementById(`api-source-${where}`);
      if (src) src.textContent = saved ? "(saved choice)" : "(this site)";
      const inp = document.getElementById(`api-input-${where}`);
      if (inp && !inp.value) inp.value = saved || "";
      if (where === "top") box.classList.remove("hidden");
    }
    function apiAccessResult(where, text, ok) {
      const el = document.getElementById(`api-result-${where}`);
      if (!el) return;
      el.textContent = text;
      el.style.color = ok === true ? "#86efac" : ok === false ? "#fca5a5" : "";
    }
    function apiAccessPreset(where, url) {
      const inp = document.getElementById(`api-input-${where}`);
      if (inp) inp.value = url;
      apiAccessResult(where, `Selected ${url}. Click Save to use it, or Test Connection to check it first.`);
    }
    function apiAccessStore(value) {
      try {
        if (value) localStorage.setItem(API_BASE_KEY, value); else localStorage.removeItem(API_BASE_KEY);
        return true;
      } catch (e) { return false; }
    }
    function apiAccessSave(where) {
      const inp = document.getElementById(`api-input-${where}`);
      const c = apiBaseCheck(inp ? inp.value : "");
      if (c.error) { apiAccessResult(where, "Not saved: " + c.error, false); return; }
      if (location.protocol === "https:" && c.value.startsWith("http://")) {
        apiAccessResult(where, "Not saved: this page is https, and browsers block https pages from calling http:// addresses. Use an https address.", false);
        return;
      }
      const same = c.value === API_BASE_DEFAULT.replace(/\/+$/, "");
      if (!apiAccessStore(same ? "" : c.value)) { apiAccessResult(where, "Not saved: this browser does not allow saving settings.", false); return; }
      apiAccessResult(where, `Saved ${same ? "this site" : c.value}. Reloading…`, true);
      setTimeout(() => location.reload(), 400);
    }
    function apiAccessReset(where) {
      apiAccessStore("");
      apiAccessResult(where, "Reset to this site. Reloading…", true);
      setTimeout(() => location.reload(), 400);
    }
    async function apiAccessPing(base, path) {
      const ctl = typeof AbortController === "function" ? new AbortController() : null;
      const timer = ctl ? setTimeout(() => ctl.abort(), 8000) : null;
      try {
        const res = await fetch(base + path, { cache: "no-store", signal: ctl ? ctl.signal : undefined });
        let data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        return { status: res.status, data };
      } catch (e) {
        return { error: e && e.name === "AbortError" ? "timed out after 8 seconds" : "could not connect (server not running, wrong address, blocked by the browser, or no internet)" };
      } finally { if (timer) clearTimeout(timer); }
    }
    async function apiAccessTest(where) {
      const inp = document.getElementById(`api-input-${where}`);
      const typed = inp && inp.value.trim() ? inp.value : API_BASE_ACTIVE;
      const c = apiBaseCheck(typed);
      if (c.error) { apiAccessResult(where, "Cannot test: " + c.error, false); return; }
      if (location.protocol === "https:" && c.value.startsWith("http://")) {
        apiAccessResult(where, `Failed: ${c.value} is http://, and this page is https. Browsers block https pages from calling http:// addresses.`, false);
        return;
      }
      apiAccessResult(where, `Testing ${c.value}…`);
      let r = await apiAccessPing(c.value, "/healthz");
      let path = "/healthz";
      if (!r.error && (r.status === 404 || r.status === 405)) { r = await apiAccessPing(c.value, "/api/stats"); path = "/api/stats"; }
      if (r.error) { apiAccessResult(where, `Failed: ${c.value} - ${r.error}.`, false); return; }
      if (r.status >= 200 && r.status < 300 && r.data && typeof r.data === "object") {
        const bits = [];
        if (path === "/healthz") {
          if (r.data.ok === false) { apiAccessResult(where, `Failed: ${c.value} answered, but reports a database problem (ok: false).`, false); return; }
          if ("poller_running" in r.data) bits.push("poller " + (r.data.poller_running ? "running" : "not running"));
          if (("owner_" + "key_configured") in r.data) bits.push("owner key " + (r.data["owner_" + "key_configured"] ? "configured" : "missing"));
        }
        apiAccessResult(where, `Success: ${c.value}${path} answered HTTP ${r.status}${bits.length ? " (" + bits.join(", ") + ")" : ""}.`, true);
        return;
      }
      if (r.status === 503) { apiAccessResult(where, `Failed: ${c.value}${path} answered HTTP 503 (server up, but its database check failed).`, false); return; }
      apiAccessResult(where, `Failed: ${c.value}${path} answered HTTP ${r.status}${r.data ? "" : " (not an OD Insurance response)"}.`, false);
    }
    (function apiAccessInit() {
      if (typeof location === "undefined" || typeof document === "undefined" || !document.getElementById) return;   // not a browser page
      let dev = false;
      try { dev = new URLSearchParams(location.search).get("dev") === "1"; } catch (e) {}
      if (dev || location.hostname === "localhost" || location.hostname === "127.0.0.1" || location.hostname === "[::1]") {
        const header = document.querySelector("header");
        if (header && !document.getElementById("api-access-top")) {
          const top = document.createElement("div");
          top.id = "api-access-top";
          top.className = "max-w-6xl mx-auto mb-8";
          header.insertAdjacentElement("afterend", top);
        }
        apiAccessShow("top");
      }
      const dash = typeof MutationObserver === "function" ? document.getElementById("owner-dashboard") : null;
      if (dash) {
        const sync = () => { if (!dash.classList.contains("hidden")) apiAccessShow("settings"); };
        new MutationObserver(sync).observe(dash, { attributes: true, attributeFilter: ["class"] });
        sync();
      }
    })();
      // inline onclick handlers in the card need these on window
      Object.assign(window, { apiAccessPreset, apiAccessReset, apiAccessSave, apiAccessTest });
    })();



    // ---- t340u: customer testimonials ----------------------------------------------------------------------------
    // Public list: approved testimonials only. Text and name are HTML-escaped by the server (/api/testimonials), so
    // they are inserted as-is. The section stays hidden when there are none.
    async function loadTestimonials() {
      const sec = document.getElementById("testimonials"), list = document.getElementById("testimonials-list");
      if (!sec || !list) return;
      let items = [];
      try {
        const res = await fetch(`${API_BASE}/api/testimonials`);
        const d = await res.json();
        items = res.ok && d && Array.isArray(d.testimonials) ? d.testimonials : [];
      } catch (e) { items = []; }
      const cnt = document.getElementById("testimonials-count");
      if (!items.length) { list.innerHTML = ""; if (cnt) cnt.textContent = ""; sec.classList.add("hidden"); return; }
      if (cnt) cnt.textContent = "(" + items.length + (items.length === 1 ? " review" : " reviews") + ")";   // t451u
      list.innerHTML = items.map(t => `
        <figure class="bg-slate-800/50 rounded p-3" data-testimonial="${Number(t.id)}">
          <blockquote class="text-slate-200">&ldquo;${t.text}&rdquo;</blockquote>
          <figcaption class="text-xs text-slate-400 mt-2">&mdash; ${t.name ? t.name + (t.attribution === "public" && t.player_id ? " [" + Number(t.player_id) + "]" : "") : (t.verified === false ? "Customer" : "Verified customer")}, ${esc(typeof t.date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(t.date) ? tornDate(t.date) : t.date)}</figcaption>
        </figure>`).join("");
      sec.classList.remove("hidden");
    }
    // The form shows for a validated Public or Custom key with at least one paid policy (the server checks both again).
    function updateTestimonialForm(history) {
      const wrap = document.getElementById("testimonial-form-wrap");
      if (!wrap) return;
      const keyed = !!currentApiKey && !(typeof keylessSession !== "undefined" && keylessSession);
      const paid = (Array.isArray(history) ? history : []).some(p => p && p.paid_at && ["active", "expired", "replaced", "claimed"].includes(p.status));
      wrap.classList.toggle("hidden", !(keyed && paid));
    }
    // t440u: attribution choice (public / limited / anonymous) + required, unticked consent box on both review forms.
    var TESTIMONIAL_ATTR_NEEDED = "Please choose how your review should be shown: Public, Limited or Anonymous.";
    var TESTIMONIAL_CONSENT_NEEDED = "Please tick the consent box to agree that your review may be published on this site.";
    function testimonialChoice(prefix) {
      const picked = document.querySelector(`input[name="${prefix}-attribution"]:checked`);
      const consent = document.getElementById(`${prefix}-consent`);
      return { attribution: picked ? picked.value : "", consent: !!(consent && consent.checked) };
    }
    function resetTestimonialChoice(prefix) {
      const anon = document.getElementById(`${prefix}-attr-anonymous`);
      if (anon) anon.checked = true;
      const consent = document.getElementById(`${prefix}-consent`);
      if (consent) consent.checked = false;
      syncOpenTestimonialName();
    }
    function syncOpenTestimonialName() {
      const wrap = document.getElementById("testimonial-open-name-wrap");
      if (!wrap) return;
      const picked = document.querySelector('input[name="testimonial-open-attribution"]:checked');
      wrap.classList.toggle("hidden", !picked || picked.value === "anonymous");
    }
    if (typeof document.querySelectorAll === "function") {
      document.querySelectorAll('input[name="testimonial-open-attribution"]').forEach(r => r.addEventListener("change", syncOpenTestimonialName));
      syncOpenTestimonialName();
    }
    var testimonialBusy = false;
    async function submitTestimonial() {
      const out = document.getElementById("testimonial-result");
      const txt = document.getElementById("testimonial-text");
      const say = (msg, ok) => { if (out) { out.textContent = msg; out.className = "text-sm mt-2 " + (ok ? "text-green-400" : "text-amber-300"); } };
      if (!currentApiKey || (typeof keylessSession !== "undefined" && keylessSession)) { say("Validate your Public or Custom API Key to send a testimonial.", false); return; }
      const choice = testimonialChoice("testimonial");
      if (!choice.attribution) { say(TESTIMONIAL_ATTR_NEEDED, false); return; }
      if (!choice.consent) { say(TESTIMONIAL_CONSENT_NEEDED, false); return; }
      if (testimonialBusy) return;
      testimonialBusy = true;
      say("Sending...", true);
      try {
        const res = await fetch(`${API_BASE}/api/testimonials/submit`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: currentApiKey, text: txt ? txt.value : "", attribution: choice.attribution, consent: true })
        });
        const d = await res.json().catch(() => ({}));
        if (res.ok && d.success) {
          say(d.message || "Thank you! Your testimonial will appear after review.", true);
          if (txt) txt.value = "";
          resetTestimonialChoice("testimonial");
        } else {
          say(d.error || "Could not send your testimonial. Please try again.", false);
        }
      } catch (e) {
        say("Could not send your testimonial. Please try again.", false);
      } finally { testimonialBusy = false; }
    }
    // t347u: simple mode testimonial (no key, no player ID). The server saves it as pending; nothing shows until approved.
    async function submitTestimonialOpen() {
      const out = document.getElementById("testimonial-open-result");
      const txt = document.getElementById("testimonial-open-text"), name = document.getElementById("testimonial-open-name");
      const hp = document.getElementById("testimonial-open-website");
      const choice = testimonialChoice("testimonial-open");
      const say = (msg, ok) => { if (out) { out.textContent = msg; out.className = "text-sm mt-2 " + (ok ? "text-green-400" : "text-amber-300"); } };
      if (!choice.attribution) { say(TESTIMONIAL_ATTR_NEEDED, false); return; }
      if (!choice.consent) { say(TESTIMONIAL_CONSENT_NEEDED, false); return; }
      if (testimonialBusy) return;
      testimonialBusy = true;
      say("Sending...", true);
      try {
        const res = await fetch(`${API_BASE}/api/testimonials/submit`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: txt ? txt.value : "", name: choice.attribution === "anonymous" ? "" : (name ? name.value : ""),
            attribution: choice.attribution, consent: true, website: hp ? hp.value : "" })
        });
        const d = await res.json().catch(() => ({}));
        if (res.ok && d.success) {
          say(d.message || "Thank you! Your testimonial will appear after review.", true);
          if (txt) txt.value = "";
          if (name) name.value = "";
          resetTestimonialChoice("testimonial-open");
        } else {
          say(d.error || "Could not send your testimonial. Please try again.", false);
        }
      } catch (e) {
        say("Could not send your testimonial. Please try again.", false);
      } finally { testimonialBusy = false; }
    }
    // OIB-128: the review moderation card sits at the top of "2 · Needs your attention" on the Operations view, so the
    // owner sees waiting reviews as soon as the dashboard opens. The Settings tab keeps it (existing links/tests), so the
    // card moves back there while Settings is open. The markup itself is unchanged.
    function odPlaceTestimonials(tab) {
      const card = document.getElementById("od-testimonials");
      if (!card) return;
      if (tab === "settings") {
        const howto = document.getElementById("od-howto");
        if (howto && howto.parentNode && card.nextElementSibling !== howto) howto.parentNode.insertBefore(card, howto);
        return;
      }
      const claims = document.getElementById("od-sec-claims");
      if (claims && claims.parentNode && claims.previousElementSibling !== card) claims.parentNode.insertBefore(card, claims);
    }
    function odSetTestimonialPending(n) {
      n = Number(n || 0);
      const badge = document.getElementById("od-testimonial-pending-count");
      if (badge) { badge.textContent = n + " waiting for review"; badge.setAttribute("data-hot", n > 0 ? "true" : "false"); }
    }
    function odOpenPendingReviews() {
      odPlaceTestimonials("ops");
      const f = document.getElementById("od-testimonial-filter");
      if (f) f.value = "pending";
      if (typeof loadTestimonialsAdmin === "function") loadTestimonialsAdmin();
    }
    // Owner dashboard: review queue (Operations "Needs your attention", and the Settings tab).
    async function loadTestimonialsAdmin() {
      const list = document.getElementById("od-testimonial-list");
      if (!adminToken || !list) return;
      const f = (document.getElementById("od-testimonial-filter") || {}).value || "pending";
      try {
        const res = await fetch(`${API_BASE}/api/admin/testimonials?status=${encodeURIComponent(f)}`, { headers: odOwnerHeaders() });
        const d = await res.json().catch(() => ({}));
        if (!res.ok) { list.innerHTML = `<p class="od-help">${esc(d.error || ("HTTP " + res.status))}</p>`; return; }
        const items = Array.isArray(d.items) ? d.items : [];
        if (!items.length) { list.innerHTML = `<p class="od-help">No testimonials here.</p>`; return; }
        if (d.pending !== undefined) odSetTestimonialPending(d.pending);
        const btn = (id, action, label, cls) => `<button type="button" class="od-btn ${cls} od-btn-xs" data-click="testimonialAction" data-args='[${Number(id)}, "${action}"]'>${label}</button>`;
        const statusLabel = { pending: "Waiting for review", approved: "Published", rejected: "Rejected" };
        const rows = items.map(t => {
          const who = t.verified === false
            ? `${esc(t.player_name || "(no name)")} <span class="od-count">Unverified</span><div class="od-sub">No player ID (sent without a key)</div>`
            : `${esc(t.player_name || "?")} [${Number(t.player_id)}]<div class="od-sub">Player ID ${Number(t.player_id)}</div>`;
          const lab = { public: "Public", limited: "Limited", anonymous: "Anonymous" }[t.attribution];
          const shown = t.verified === false ? (t.attribution === "anonymous" || !t.player_name ? "Customer" : "Name shown") : (t.attribution === "public" ? "Name + ID shown" : (t.show_name ? "Name shown" : "Verified customer"));
          const consent = t.consent_given ? "Consent given" : "No consent recorded";
          return `<tr>
            <td>#${Number(t.id)}</td><td>${who}</td><td>${(lab ? `<b>${esc(lab)}</b>: ` : "") + shown}<div class="od-sub">${consent}</div></td>
            <td>${esc(t.text)}</td><td>${esc(statusLabel[t.status] || t.status)}${statusLabel[t.status] ? `<div class="od-sub">${esc(t.status)}</div>` : ""}</td><td class="od-nowrap">${fmtCentral(t.created_at)}</td>
            <td class="whitespace-nowrap">${t.status !== "approved" ? btn(t.id, "approve", "Approve & Publish", "od-btn-ok") : ""} ${t.status !== "rejected" ? btn(t.id, "reject", "Reject", "od-btn-muted") : ""} ${btn(t.id, "delete", "Delete", "od-btn-danger")}</td>
          </tr>`;
        }).join("");
        list.innerHTML = `<table class="od-table"><thead><tr><th>ID</th><th>Reviewer</th><th>Attribution &amp; consent</th><th>Review</th><th>Status</th><th>Submitted</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`;
      } catch (e) { list.innerHTML = `<p class="od-help">Could not load testimonials.</p>`; }
    }
    async function testimonialAction(id, action) {
      if (action === "delete" && !confirm(`Delete testimonial #${id}? This cannot be undone.`)) return;
      const out = document.getElementById("od-testimonial-result");
      try {
        const res = await fetch(`${API_BASE}/api/admin/testimonials/${Number(id)}/${encodeURIComponent(action)}`, { method: "POST", headers: odOwnerHeaders(), body: "{}" });
        const d = await res.json().catch(() => ({}));
        if (out) out.textContent = d.message || d.error || ("HTTP " + res.status);
      } catch (e) { if (out) out.textContent = "Could not reach the server."; }
      loadTestimonialsAdmin();
      loadTestimonials();
      if (typeof loadDashboard === "function" && adminToken) loadDashboard();   // OIB-128: refresh the Pending reviews count
    }
    loadTestimonials();

    // ---- Owner sign-in modal (simple page) -------------------------------------------------------------------------
    function openOwnerModal() {
      const m = document.getElementById("owner-modal");
      if (!m) return;
      const e = document.getElementById("owner-modal-error"); if (e) e.textContent = "";
      m.classList.remove("hidden");
      const k = document.getElementById("owner-modal-key"); if (k && typeof k.focus === "function") k.focus();
    }
    function closeOwnerModal() {
      const m = document.getElementById("owner-modal");
      if (m) m.classList.add("hidden");
      const k = document.getElementById("owner-modal-key"); if (k) k.value = "";   // the key is never kept
      const e = document.getElementById("owner-modal-error"); if (e) e.textContent = "";
    }
    var ownerModalBusy = false;
    async function submitOwnerModal() {
      const k = document.getElementById("owner-modal-key"), e = document.getElementById("owner-modal-error");
      const say = (msg) => { if (e) e.textContent = msg; };
      const key = k ? String(k.value || "").trim() : "";
      if (!key) { say("Enter the owner API key."); return; }
      if (ownerModalBusy) return;
      ownerModalBusy = true;
      say("Checking...");
      try {
        // Same owner login as before: key in the POST body only, never stored or logged; 30-minute session + od_visitor_skip cookie.
        const res = await fetch(`${API_BASE}/api/admin/login`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: key })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success || !data.token) {
          if (k) k.value = "";
          say(data.error || "Sign-in failed. Check the owner API key.");
          return;
        }
        closeOwnerModal();
        adminToken = data.token;
        const oc = document.getElementById("owner-controls"); if (oc) oc.classList.remove("hidden");
        document.getElementById("owner-dashboard").classList.remove("hidden");
        const dm = document.getElementById("dash-message"); if (dm && dm.textContent === OD_SESSION_EXPIRED) dm.textContent = "";
        odMarkDashboardStale(false);   // t400u
        loadDashboard();
        if (typeof startVisitorTiles === "function") startVisitorTiles();
      } catch (err) {
        say("Could not reach the server.");
      } finally { ownerModalBusy = false; }
    }
    try {
      if (new URLSearchParams(location.search).get("owner") === "1" && odSimple()) openOwnerModal();
    } catch (e) {}

    // ---- t341u: visitor counter (owner dashboard only) -----------------------------------------------------------
    var visitorResetArmed = null;   // two-step reset: the "before" date of the first click ("" = all)
    function visitorResult(text, kind) {
      const el = document.getElementById("od-visitor-result");
      if (!el) return;
      el.hidden = !text;
      el.textContent = text || "";
      el.setAttribute("data-kind", kind || "");
    }
    function renderVisitorExclusion(d) {
      if (!d) return;
      const st = document.getElementById("od-visitor-browser-status");
      if (st) st.textContent = d.browser_excluded ? "This browser: excluded from the visitor count." : "This browser: counted as a visitor.";
      const ip = document.getElementById("od-visitor-ip");
      if (ip) ip.textContent = "Your current IP: " + (d.current_ip || "?") + (d.current_ip_excluded ? " (excluded)" : "");
      const ips = document.getElementById("od-visitor-ips");
      if (ips && document.activeElement !== ips) ips.value = d.exclude_ips || "";
      const ex = document.getElementById("od-visitor-exclude"), inc = document.getElementById("od-visitor-include");
      if (ex) ex.hidden = !!d.browser_excluded;
      if (inc) inc.hidden = !d.browser_excluded;
    }
    async function visitorCall(path, body) {
      const res = await fetch(API_BASE + path, { method: body ? "POST" : "GET", headers: odOwnerHeaders(),
        body: body ? JSON.stringify(body) : undefined });
      const d = await res.json().catch(() => ({}));
      if (res.status === 401) return { ok: false, msg: "Owner session expired. Validate your API key again.", d };
      return { ok: res.ok && d.success !== false, msg: d.message || d.error || ("HTTP " + res.status), d };
    }
    async function loadVisitorExclusion() {
      if (!adminToken || !document.getElementById("od-visitors")) return;
      try {
        const r = await visitorCall("/api/admin/visitors/exclusion");
        if (r.ok) renderVisitorExclusion(r.d);
      } catch (e) { /* the card keeps its last state */ }
    }
    async function visitorExcludeAction(path, body) {
      visitorResult("Saving…", "busy");
      try {
        const r = await visitorCall(path, body || {});
        if (r.ok) renderVisitorExclusion(r.d);
        visitorResult(r.ok ? r.msg : "Not saved: " + r.msg, r.ok ? "ok" : "bad");
      } catch (e) { visitorResult("Could not reach the server.", "bad"); }
    }
    function visitorExclude() { return visitorExcludeAction("/api/admin/visitors/exclude"); }
    function visitorInclude() { return visitorExcludeAction("/api/admin/visitors/include"); }
    function visitorSaveIps() {
      const el = document.getElementById("od-visitor-ips");
      return visitorExcludeAction("/api/admin/visitors/exclude-ips", { ips: el ? String(el.value || "") : "" });
    }
    async function visitorReset() {
      const el = document.getElementById("od-visitor-reset-before");
      const before = el ? String(el.value || "") : "";
      const what = before ? ("visitor counts before " + before) : "ALL visitor counts";
      if (visitorResetArmed !== before) {
        visitorResetArmed = before;
        visitorResult("Click Reset visitor counts again to delete " + what + ". This cannot be undone.", "busy");
        return;
      }
      visitorResetArmed = null;
      await visitorExcludeAction("/api/admin/visitors/reset", { confirm: true, before: before });
      if ((document.getElementById("report-name") || {}).value === "visitors") loadReport();
    }
    function visitorDayStr(daysAgo) {
      return new Date(Date.now() - daysAgo * 86400000).toISOString().slice(0, 10);
    }
    function visitorRange(which) {
      const f = document.getElementById("flt-from"), t = document.getElementById("flt-to");
      if (!f || !t) return;
      if (which === "all") { f.value = ""; t.value = ""; }
      else { const n = which === "today" ? 0 : (parseInt(which, 10) || 1) - 1; f.value = visitorDayStr(n); t.value = visitorDayStr(0); }
      loadReport();
    }
    function renderVisitorReport(name, data) {
      const range = document.getElementById("visitor-range"), per = document.getElementById("visitor-periods");
      const on = name === "visitors";
      if (range) range.hidden = !on;
      if (!per) return;
      const p = on && data && data.periods;
      per.hidden = !p;
      if (!p) { per.textContent = ""; return; }
      const f = (label, x) => label + ": " + odNum(x.page_views) + " views, " + odNum(x.daily_unique_visitors) + " daily unique visitors";
      per.textContent = [f("Today", p.today), f("Last 7 days", p.last_7_days), f("Last 30 days", p.last_30_days), f("All time", p.all_time)].join(" · ");
    }

    // ---- OIB-154: owner manual policy entry (Owner Dashboard only) ------------------------------------
    var manualPolicyTypes = null;
    async function loadManualPolicyTypes() {
      if (!adminToken || !document.getElementById("mp-type")) return;
      if (!manualPolicyTypes) {
        try {
          const d = await adminFetch("/api/admin/manual-policy");
          if (!d || d.error || !Array.isArray(d.types)) return;
          manualPolicyTypes = d.types;
        } catch (e) { return; }
        const tsel = document.getElementById("mp-type");
        tsel.innerHTML = manualPolicyTypes.map(t => '<option value="' + esc(t.policy_type) + '">' + esc(t.name) + '</option>').join("");
        const msel = document.getElementById("mp-mult");
        msel.innerHTML = Array.from({ length: 10 }, (_, i) => '<option value="' + (i + 1) + '">' + (i + 1) + 'x</option>').join("");
      }
      manualPolicyDefaults();
    }
    function manualPolicyDefaults() {
      if (!manualPolicyTypes) return;
      const t = manualPolicyTypes.find(x => x.policy_type === document.getElementById("mp-type").value) || manualPolicyTypes[0];
      const m = Number(document.getElementById("mp-mult").value) || 1;
      const prem = t && t.premiums ? t.premiums[String(m)] : null;
      const pin = document.getElementById("mp-premium");
      if (pin && prem != null) pin.placeholder = String(prem);
      const pv = document.getElementById("mp-preview");
      if (pv && t) {
        const dur = t.hours % 24 === 0 ? (t.hours / 24) + (t.hours === 24 ? " day" : " days") : t.hours + " hours";
        pv.textContent = "Default premium for " + t.name + " " + m + "x: " + prem + " Xanax. Coverage lasts " + dur + ".";
      }
    }
    async function submitManualPolicy() {
      const msg = document.getElementById("mp-message");
      const val = id => (document.getElementById(id) || {}).value || "";
      const body = {
        player_id: val("mp-player-id").trim(),
        player_name: val("mp-player-name").trim(),
        policy_type: val("mp-type"),
        multiplier: Number(val("mp-mult")) || val("mp-mult"),
        start: val("mp-start").trim(),
        premium: val("mp-premium").trim(),
        overdose_x: !!(document.getElementById("mp-odx") || {}).checked,
        note: val("mp-note").trim(),
      };
      try {
        const d = await adminFetch("/api/admin/manual-policy", body);
        if (msg) msg.textContent = d.message || d.error || "";
        if (d && d.success) {
          ["mp-player-id", "mp-player-name", "mp-start", "mp-premium", "mp-note"].forEach(id => { const el = document.getElementById(id); if (el) el.value = ""; });
          const ox = document.getElementById("mp-odx"); if (ox) ox.checked = false;
          loadDashboard();
        }
      } catch (e) {
        if (msg) msg.textContent = "Could not reach the server.";
      }
    }

    // ---- t327u: strict Content-Security-Policy support ----------------------------------------------------------------
    // The page has no inline scripts or inline event handlers. Buttons, forms and checkboxes name a global function in
    // data-click / data-submit / data-change, with optional JSON arguments in data-args ("$event" = the event,
    // "$this" = the element, "$checked" = the checkbox state). Like inline handlers, every matching ancestor runs
    // (innermost first) unless a handler calls event.stopPropagation(). data-prevent cancels the default action.
    function odDashPage(key, offset) { dashPages[key] = offset; loadDashboard(); }
    function odDownloadUnmatched() { downloadExport(showClosedUnmatched ? "unmatched_payments" : "unmatched"); }
    function odDownloadReport() { downloadExport(document.getElementById("report-name").value); }
    (function () {
      function odArgs(el, e) {
        let a = [];
        if (el.dataset.args) { try { a = JSON.parse(el.dataset.args); } catch (_) { a = []; } }
        if (!Array.isArray(a)) a = [a];
        return a.map(v => v === "$event" ? e : v === "$this" ? el : v === "$checked" ? el.checked : v);
      }
      function run(kind, e) {
        const attr = "data-" + kind;
        let el = e.target && e.target.nodeType === 1 ? e.target : (e.target && e.target.parentElement);
        while (el) {
          if (el.hasAttribute(attr)) {
            if (el.hasAttribute("data-prevent")) e.preventDefault();
            const fn = window[el.getAttribute(attr)];
            if (typeof fn === "function") fn.apply(el, odArgs(el, e));
            else console.error("No handler " + el.getAttribute(attr));
            if (e.cancelBubble) break;
          }
          el = el.parentElement;
        }
      }
      if (typeof document === "undefined" || typeof document.addEventListener !== "function") return;   // not a browser page
      ["click", "submit", "change"].forEach(k => document.addEventListener(k, e => run(k, e)));
    })();


    // ---- OIB-140: Monitored customers (owner dashboard only) ------------------------------------------
    function monitoredClaimsText(m) {
      const bs = m.claims_by_status || {}, bd = m.claims_by_drug || {};
      const lab = { pending: "To pay", needs_review: "Needs review", paid: "Paid", rejected: "Denied" };
      const parts = Object.keys(bs).map(k => `${esc(bs[k])} ${esc(lab[k] || k)}`);
      const drugs = Object.keys(bd).map(k => `${esc(bd[k])} ${esc(k)}`);
      return `${esc(m.claim_count || 0)}${parts.length ? `<div class="od-sub">${parts.join(" · ")}</div>` : ""}${drugs.length ? `<div class="od-sub">${drugs.join(" · ")}</div>` : ""}`;
    }
    function renderMonitoredRows(list) {
      const box = document.getElementById("dash-monitored");
      if (!box) return;
      const rows = Array.isArray(list) ? list : [];
      const cnt = document.getElementById("dash-monitored-count");
      if (cnt) cnt.textContent = String(rows.length);
      box.innerHTML = dashTable(
        ["Customer", "Note", { label: "Policies", right: true }, "Claims", { label: "Xanax paid", right: true }, "Flagged", "Actions"],
        rows.map(m => `<tr>
          <td>${playerLink(m.player_id, m.player_name)} <span class="od-badge od-b-orange">Monitored</span></td>
          <td class="od-note">${esc(m.note || "")}</td>
          <td class="od-r od-num">${esc(m.policy_count || 0)}</td>
          <td>${monitoredClaimsText(m)}</td>
          <td class="od-r od-num">${esc(m.paid_xanax || 0)}</td>
          <td class="od-nowrap">${esc(fmtCentral(m.flagged_at))}</td>
          <td><div class="od-actions">${actBtn("Edit note", ["monitoredEditNote", String(m.player_id), m.note || ""], "bg-slate-600 hover:bg-slate-500")}${actBtn("Unflag", ["monitoredUnflag", String(m.player_id)], "bg-red-800 hover:bg-red-700")}</div></td>
        </tr>`), "No customers are flagged for monitoring.");
    }
    async function renderMonitored() {
      if (!adminToken || !document.getElementById("dash-monitored")) return;
      try {
        const d = await adminFetch("/api/admin/monitored");
        if (d.error) { document.getElementById("dash-monitored-message").textContent = d.error; return; }
        renderMonitoredRows(d.customers);
      } catch (e) {
        document.getElementById("dash-monitored-message").textContent = "Could not reach the server.";
      }
    }
    async function monitoredSend(path, method, body) {
      const msg = document.getElementById("dash-monitored-message");
      try {
        const res = await fetch(`${API_BASE}${path}`, {
          method,
          headers: Object.assign({ "Authorization": `Bearer ${adminToken}` }, body ? { "Content-Type": "application/json" } : {}),
          cache: "no-store",
          body: body ? JSON.stringify(body) : undefined
        });
        const data = await res.json();
        if (res.status === 401) odSessionExpired();
        if (msg) msg.textContent = data.message || data.error || "";
        if (data.customers) renderMonitoredRows(data.customers);
      } catch (e) {
        if (msg) msg.textContent = "Could not reach the server.";
      }
      loadDashboard();
    }
    async function monitoredAdd() {
      const idEl = document.getElementById("monitored-player-id"), noteEl = document.getElementById("monitored-note");
      const pid = String((idEl && idEl.value) || "").trim();
      if (!/^[0-9]{1,10}$/.test(pid)) { document.getElementById("dash-monitored-message").textContent = "Enter a valid Torn player ID (numbers only)."; return; }
      const note = String((noteEl && noteEl.value) || "").trim();
      await monitoredSend("/api/admin/monitored", "POST", note ? { player_id: pid, note } : { player_id: pid });
      if (idEl) idEl.value = "";
      if (noteEl) noteEl.value = "";
    }
    async function monitoredEditNote(pid, current) {
      const note = prompt(`Monitoring note for player [${pid}]:`, current || "");
      if (note === null) return;
      await monitoredSend("/api/admin/monitored", "POST", { player_id: pid, note: note.trim() || "Monitor claim history" });
    }
    async function monitoredUnflag(pid) {
      if (!confirm(`Stop monitoring player [${pid}]? The Monitored badge will be removed.`)) return;
      await monitoredSend(`/api/admin/monitored/${encodeURIComponent(pid)}`, "DELETE");
    }
