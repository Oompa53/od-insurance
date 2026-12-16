-- Schema (no data) of an older OD Insurance database, from before referrals, testimonials and the visitor counter.
-- Used by tests/test_upgraded_db.py: init_db() must upgrade it in place and every owner report must still work.
CREATE TABLE policies (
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
            , status TEXT, paid_at INTEGER, duration_hours INTEGER, note TEXT, test_mode INTEGER NOT NULL DEFAULT 0, refund_status TEXT, refunded_at INTEGER, faction_id INTEGER, faction_name TEXT, odx_detected_at INTEGER, loyalty_disabled INTEGER NOT NULL DEFAULT 0, dose_cap INTEGER NOT NULL DEFAULT 0, doses_used INTEGER, doses_checked_at INTEGER, end_reason TEXT, cap_reached_at INTEGER, multiplier INTEGER, loyalty_tier_at_purchase TEXT, qualifying_premium_at_purchase INTEGER, tier_ladder INTEGER);
CREATE TABLE claims (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_id  INTEGER NOT NULL REFERENCES policies(id),
                player_id  INTEGER NOT NULL,
                event_text TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            , source TEXT, drug TEXT, od_count INTEGER, window_start INTEGER, od_time INTEGER, payout INTEGER, payout_json TEXT, note TEXT, reason TEXT, reviewed_at INTEGER, paid_at INTEGER, manual_ack INTEGER NOT NULL DEFAULT 0, manual_text TEXT, verify_verdict TEXT, verify_json TEXT, claim_ordinal INTEGER, base_payout INTEGER, loyalty_bonus INTEGER, xanax_price_usd INTEGER, usd_value INTEGER, price_source TEXT, price_recorded_at INTEGER);
CREATE TABLE settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
CREATE TABLE processed_events (
                event_id     TEXT PRIMARY KEY,
                policy_id    INTEGER NOT NULL,
                event_time   INTEGER NOT NULL,
                event_text   TEXT,
                processed_at INTEGER NOT NULL
            );
CREATE TABLE od_trackers (
                player_id  INTEGER PRIMARY KEY,
                overdoses  INTEGER NOT NULL,
                xanax      INTEGER, ecstasy INTEGER, lsd INTEGER, vicodin INTEGER, total INTEGER,
                checked_at INTEGER NOT NULL,
                source     TEXT
            );
CREATE TABLE policy_snapshots (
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
CREATE TABLE overdoses (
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
CREATE TABLE unmatched_payments (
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
CREATE INDEX idx_pol_player ON policies(player_id);
CREATE INDEX idx_claims_policy ON claims(policy_id);
CREATE INDEX idx_pol_player_name ON policies(player_name COLLATE NOCASE);
CREATE INDEX idx_pol_type_status ON policies(policy_type, status);
CREATE INDEX idx_pol_status_created ON policies(status, created_at);
CREATE INDEX idx_pol_status_paid ON policies(status, paid_at);
CREATE INDEX idx_pol_status_end ON policies(status, end_time);
CREATE INDEX idx_pol_status_refund ON policies(status, refund_status);
CREATE INDEX idx_claims_player ON claims(player_id);
CREATE INDEX idx_claims_status_created ON claims(status, created_at);
CREATE INDEX idx_claims_status_odtime ON claims(status, od_time);
CREATE INDEX idx_claims_status_paid ON claims(status, paid_at);
CREATE INDEX idx_unmatched_status_time ON unmatched_payments(status, event_time);
CREATE INDEX idx_unmatched_sender ON unmatched_payments(sender_id);
CREATE INDEX idx_overdoses_player_time ON overdoses(player_id, detected_at);
CREATE INDEX idx_processed_policy ON processed_events(policy_id);
CREATE UNIQUE INDEX ux_claims_player_od ON claims(player_id, od_count) WHERE od_count IS NOT NULL AND status != 'rejected';
