(function () {
  "use strict";

  const dashboard = document.getElementById("tcpc-referrals");
  if (!dashboard) return;

  // Live data will be injected here by the backend or fetched via API
  // Example shape expected:
  // const liveData = { playerId: "...", referringCustomer: {...}, referredCustomer: {...} };

  const formatNumber = (number) => Number(number).toLocaleString("en-US");
  const formatXanax = (number, decimals = 0) =>
    Number(number).toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals
    }) + " Xanax";

  function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value;
  }

  function renderReferringCustomer(data) {
    const customer = data.referringCustomer || {};
    const unpaidHundredths = Math.max(0, (customer.lifetimeCommissionHundredths || 0) - (customer.paidCommissionHundredths || 0));
    const nextDistribution = Math.floor(unpaidHundredths / 100);
    const fractionalCarryover = (unpaidHundredths % 100) / 100;

    setText("ref-total-customers", formatNumber(customer.totalReferredCustomers || 0));
    setText("ref-active-customers", formatNumber(customer.activeReferredCustomers || 0));
    setText("ref-commission-rate", (customer.commissionRatePercent || 2) + "%");
    setText("ref-qualifying-premiums", formatNumber(customer.qualifyingPremiums || 0));
    setText("ref-lifetime-earnings", formatXanax((customer.lifetimeCommissionHundredths || 0) / 100, 2));
    setText("ref-paid-commissions", formatXanax((customer.paidCommissionHundredths || 0) / 100));
    setText("ref-next-distribution", formatXanax(nextDistribution));
    setText("ref-fractional-balance", formatXanax(fractionalCarryover, 2));

    const referralUrl = new URL(window.location.origin + "/");
    referralUrl.searchParams.set("ref", String(data.playerId || ""));
    const linkInput = document.getElementById("ref-personal-link");
    if (linkInput) linkInput.value = referralUrl.toString();
  }

  function renderReferredCustomer(data) {
    const customer = data.referredCustomer || {};
    const section = document.getElementById("referred-customer-section");
    if (!customer || !customer.eligible) {
      if (section) section.hidden = true;
      return;
    }
    if (section) section.hidden = false;

    const threshold = Math.max(1, customer.welcomeThreshold || 50);
    const premiums = Math.max(0, customer.qualifyingPremiums || 0);
    const remaining = Math.max(0, threshold - premiums);
    const progress = Math.min(100, (premiums / threshold) * 100);

    setText("ref-welcome-reward", formatXanax(customer.welcomeReward || 1));
    setText("ref-welcome-premiums", formatNumber(premiums) + " / " + formatNumber(threshold) + " Xanax");
    setText("ref-welcome-percentage", Math.round(progress) + "%");

    const fill = document.getElementById("ref-welcome-progress-fill");
    if (fill) fill.style.width = progress + "%";

    const progressBar = document.getElementById("ref-welcome-progress");
    if (progressBar) {
      progressBar.setAttribute("aria-valuemax", String(threshold));
      progressBar.setAttribute("aria-valuenow", String(Math.min(premiums, threshold)));
    }

    if (customer.rewardPaid) {
      setText("ref-welcome-status", "Welcome Reward Paid");
      setText("ref-welcome-message", "Your welcome reward has been distributed.");
    } else if (remaining === 0) {
      setText("ref-welcome-status", "Qualified — Awaiting Distribution");
      setText("ref-welcome-message", "Congratulations! You have qualified for your one-time welcome reward.");
    } else {
      setText("ref-welcome-status", "In Progress");
      setText("ref-welcome-message", "Complete another " + formatNumber(remaining) + " Xanax in qualifying premiums to earn your welcome reward.");
    }
  }

  document.getElementById("ref-copy-button")?.addEventListener("click", async function () {
    const input = document.getElementById("ref-personal-link");
    try {
      await navigator.clipboard.writeText(input.value);
      setText("ref-copy-status", "Referral link copied successfully!");
    } catch (error) {
      if (input) {
        input.focus();
        input.select();
      }
      setText("ref-copy-status", "Please copy the selected referral link manually.");
    }
  });

  // This function will be called with live data from the backend
  window.renderReferralDashboard = function (data) {
    renderReferringCustomer(data);
    renderReferredCustomer(data);
  };

})();
