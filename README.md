# od-insurance

## Policy statuses

- `pending`: registered, waiting for the Xanax payment (24 hours to pay).
- `unpaid`: a registration that was never paid within 24 hours of creation. Terminal sunset status, persisted at startup, every poller cycle (about once a minute) and when the API is accessed. The row is kept. It is not the paid `expired` status and counts for nothing in loyalty, referrals, financials or liability. Hidden from the customer history, the owner pending list and the default owner Policies list; the owner can still list these rows with the "Unpaid" policy status filter. A payment sent more than 24 hours after registering is recorded as an unmatched payment for owner review and never activates the policy.
- `active`: paid, coverage running.
- `expired`: paid, coverage ended (counts like `active` for loyalty, referrals, financials and liability).
- `replaced`, `rejected`: see the code.
