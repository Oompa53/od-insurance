// Tailwind CSS v3.4.17 build config for static/tailwind.css (t327u: replaces the cdn.tailwindcss.com browser script,
// which a strict Content-Security-Policy would block). Rebuild with: bash tailwind/build.sh
module.exports = {
  content: ["./index.html", "./static/app.js", "./static/od-referrals.js"],
  // Classes that only appear when JavaScript adds them. Most are written out in full in static/app.js (so the scan finds
  // them); these are listed as well to be safe.
  safelist: ["hidden", "mt-6", "quicknav-flash"],
  theme: { extend: {} },
  plugins: [],
};
