# od-insurance

## Policy statuses

- `pending`: registered, waiting for the Xanax payment (24 hours to pay).
- `unpaid`: a registration that was never paid within 24 hours of creation. Terminal sunset status, persisted at startup, every poller cycle (about once a minute) and when the API is accessed. The row is kept. It is not the paid `expired` status and counts for nothing in loyalty, referrals, financials or liability. Hidden from the customer history, the owner pending list and the default owner Policies list; the owner can still list these rows with the "Unpaid" policy status filter. A payment sent more than 24 hours after registering is recorded as an unmatched payment for owner review and never activates the policy.
- `active`: paid, coverage running.
- `expired`: paid, coverage ended (counts like `active` for loyalty, referrals, financials and liability).
- `replaced`, `rejected`: see the code.

## API keys and Overdose X

- t223u: the site asks customers only for a **Public** API key, and the "I have Overdose X" box is how a buyer declares the perk. Minimal or higher keys are still accepted silently and still auto-detect Overdose X (checkbox ticked or unticked and locked), so existing users are unaffected.

- Customers can use a **Public** or a **Minimal** (or higher) Torn API key. The key is sent in the POST body only, checked with Torn (`/v2/key/info`), and never stored or logged.
- `perks` is only requested when the key can read it (Minimal, Limited, Full, or a Custom key that lists it). Overdose X is then **detected** automatically. If that read fails unexpectedly the lookup falls back to `basic,profile` instead of failing the validation.
- Public keys (and Custom keys without `perks`) cannot show perks, so the buyer ticks **"I have Overdose X"** when buying. The server accepts a declaration only when the key could not show perks; a Minimal+ key that shows no perk cannot declare (refused). A client-sent `has_overdose_x` is never used.
- Each policy stores the effective flag (`has_overdose_x`, used by payouts, liability and reports), `odx_declared` and `odx_source` (`detected`, `declared` or `none`; older rows are read as `detected`/`none`). Overdose X does not change premiums.
- A claim on a **declared** Overdose X policy is held for review ("self-declared, not verified"). Check the player's faction perk in Torn, then `approve <claim_id> odx=on` or `odx=off`. Owner views and CSVs show the source.
- Owner access (dashboard login, owner-only routes, owner Test Purchase) still needs a Minimal or higher key; a Public key is refused there.
