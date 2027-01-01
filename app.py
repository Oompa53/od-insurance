#!/usr/bin/env python3
"""OompaX's Torn City OD Insurance - Flask + SQLite backend for index.html.

Run the server:          python app.py            ->  http://localhost:5000  (PORT env var to change)
Production (Railway):    gunicorn -c gunicorn.conf.py app:app   (one worker + threads; see README-DEPLOY.md)
Confirm a payment:       python app.py confirm <policy_id>
Check payments + ODs:    python app.py poll       |  python app.py odcheck
Sales switch:            python app.py sales on | off | status
Owner lists/actions:     python app.py summary | claims [all] | unmatched [all] | forwards [all] | refunds | overdoses
                         python app.py pay <claim_id> | reject|deny <claim_id> <reason>
                         python app.py approve <claim_id> [drug] [payout] [odx=on|off] [tier=N]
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

from flask import Flask, Response, g, has_request_context, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

# ----------------------------------------------------------------------------- config
# Server-side policy config, mirroring `const policies` in index.html.
# Keys are the page's policy ids. Cost in Xanax = base * multiplier.
# Client-sent duration/max_claims are ignored; these values are authoritative.
def _week_tier(base, message):
    """Retired old Weekly Premium tier (week1/2/3, one policy type per premium; formerly "Weekly First-Overdose Protection"). Kept only so
    existing rows keep their terms: fixed premium, 2 claims, 7 days, at most 21 Xanax doses, fixed payout per
    claim (see PAYOUTS), loyalty and Overdose X apply. No longer sold or matched: replaced by `weekprot`."""
    return {"base": base, "mults": [1], "hours": 168, "message": message, "max_claims": 2,
            "max_doses": 21, "fixed_payout": True, "retired": True}


POLICIES = {
    # Ecstasy: loyalty bonus does not apply to policies registered after this change. Each policy row stores
    # loyalty_disabled (set at registration), so Ecstasy rows registered before the change keep their loyalty bonus.
    # Sold at 1 / 2 / 3 Xanax (1x-3x) since t127u; rows bought at 4 or 5 keep their stored multiplier and payout. 1 claim.
    "ecstasy":  {"base": 1,  "mults": [1, 2, 3],       "hours": 2,   "message": "OD ECSTASY",  "max_claims": 1,
                 "loyalty": False},
    # Retired: the Vicodin policy is no longer sold or matched (OD VICODIN payments go to unmatched for refund).
    # Kept so existing Vicodin rows still display and claim under their original terms (2 hours, Vicodin only,
    # 1 claim, 30/38 x mult).
    "vicodin":  {"base": 1,  "mults": [1, 2],          "hours": 2,   "message": "OD VICODIN",  "max_claims": 1,
                 "retired": True},
    # Retired: the LSD policy is no longer sold or matched (OD LSD payments go to unmatched for refund). Kept so
    # existing LSD rows still display and claim under their original terms (2 hours, LSD only, 1 claim, 12/16 x mult).
    "lsd":      {"base": 1,  "mults": [1, 2],          "hours": 2,   "message": "OD LSD",      "max_claims": 1,
                 "retired": True},
    # Xanax 1 Dose: premium 1-3 Xanax (multiplier 1x-3x like Ecstasy; 4x / 5x no longer sold since t127u, rows bought at 4 or 5
    # keep their stored multiplier), payout 36/42 x multiplier since t214u (33/39 before: see PAYOUT_VERSIONS), no loyalty bonus,
    # and at most 1 Xanax dose may be taken during coverage at every multiplier (more -> claim goes to needs_review).
    # Duration (t196u): 1 hour -> 2 hours for NEW policies (the one-dose limit is unchanged). Each row stores its own
    # duration_hours at registration, so rows registered before the change keep 1 hour.
    "xanax1":   {"base": 1,  "mults": [1, 2, 3],       "hours": 2,   "message": "OD XANAX1",   "max_claims": 1,
                 "max_doses": 1, "loyalty": False},
    # Retired: no longer sold or matched (OD STACK payments go to unmatched for refund). Kept so existing
    # stack48 rows still display, follow the stacking rules and calculate claims under their original terms.
    "stack48":  {"base": 2,  "mults": [1, 2, 3, 4],    "hours": 48,  "message": "OD STACK",    "max_claims": 2,
                 "retired": True},
    # Catastrophic Stack Protection: fixed 3 Xanax premium, 1 claim, payout tier = which Xanax in the stack
    # caused the overdose (Xanax taken counter delta since the activation baseline). See STACKCAT_TIERS.
    # Only the first four Xanax doses are covered (t127u): new rows store dose_cap 4, so coverage ends once 4 Xanax have
    # been taken and an overdose on the 5th+ dose is not covered (same dose-cap code path as Monthly Flex / Weekly).
    # Rows sold before keep dose_cap 0 (a 5th+ dose still goes to owner review, as before).
    # Two tiers (t128u): 1x = 4 Xanax, 2x = 7 Xanax (not a multiple of 4, so the premiums are listed per multiplier in
    # "premiums"). Payout ladder = STACKCAT_TIERS x the row's stored multiplier. Rows sold at the earlier 3 Xanax (and
    # pending 3-Xanax rows) keep premium 3 and their stored multiplier 1, i.e. the 1x ladder, unchanged.
    # t214u: 3x added = 12 Xanax (3 x the 1x premium), payout ladder x 3 (same rule as 2x: ladder x stored multiplier);
    # dose_cap 4 and 1 claim at every multiplier. 1x / 2x unchanged.
    "stackcat": {"base": 4,  "mults": [1, 2, 3],       "hours": 48,  "message": "OD STACKCAT", "max_claims": 1,
                 "tiers": "stackcat", "dose_cap": 4, "premiums": {1: 4, 2: 7, 3: 12}},
    # Full Happy Jump: 2 / 4 / 6 / 8 Xanax = 1x-4x (already more than 1x-3x, unchanged). Xanax OD 7/9 x multiplier; Ecstasy OD
    # 22/26 x multiplier since t214u (20/24 before: see FULLJUMP_ECSTASY_VERSIONS, chosen by the row's payout_version).
    # t425u: back-end only dose caps for NEW Happy Jump rows: 4 Xanax (dose_cap) and 1 Ecstasy (ecstasy_dose_cap).
    # Coverage ends only once BOTH caps are reached. Rows registered before keep 0 / 0 (grandfathered, no caps).
    "fulljump": {"base": 2,  "mults": [1, 2, 3, 4],    "hours": 72,  "message": "OD Happy Jump",     "max_claims": 1,
                 "dose_cap": 4, "ecstasy_dose_cap": 1},
    # Retired: the 7-day Xanax policy is no longer sold or matched (OD WEEKLY payments go to unmatched for
    # refund). Kept so existing weekly rows still display, follow the stacking rules and claim under their
    # original terms (2 claims, 16/20 x multiplier).
    "weekly":   {"base": 10, "mults": [1, 2, 3],       "hours": 168, "message": "OD WEEKLY",   "max_claims": 2,
                 "retired": True},
    # Weekly Premium (internal id weekprot, message OD WEEK; formerly "Weekly First-Overdose Protection"): ONE policy, multiplier chosen by the premium like Ecstasy (20 / 40 / 60
    # Xanax = 1x / 2x / 3x; payout 31/37 per claim x multiplier + loyalty once since t197u, 30/35 before: see PAYOUT_VERSIONS). Rows bought at the earlier 18 / 36 / 54 (and
    # 10 / 20 / 30) premiums keep their stored multiplier and terms (see policies.multiplier, LEGACY_PREMIUM_MULTS). Message OD WEEK. 2 claims,
    # 7 days, at most 21 Xanax doses over the whole policy. Still active after the 1st claim; "claimed" after the 2nd.
    # Hard cap (t127u): new rows store dose_cap 21 and use the Monthly Flex dose-cap path (coverage ends at the 21st dose; an
    # overdose after it is not covered, no manual review). Rows sold before keep dose_cap 0: more than 21 -> needs_review.
    # Each policy row stores its own max_claims, so policies sold while it allowed 1 claim keep 1 (t122u: back to 2 claims for NEW policies).
    "weekprot": {"base": 20, "mults": [1, 2, 3],       "hours": 168, "message": "OD WEEK",     "max_claims": 2,
                 "max_doses": 21, "dose_cap": 21},
    # Weekly Essential (internal id weekess, message OD WEEKESS): 2 claims for NEW policies, 7 days, at
    # most 21 Xanax doses (hard cap for new rows, same as Weekly Premium: dose_cap 21), Xanax only, loyalty + ODX, but base 11: 11 / 22 / 33 Xanax = 1x / 2x / 3x, payout
    # 16/20 per claim x multiplier + loyalty once. Rows bought at the earlier 10 / 20 / 30 keep their stored multiplier. Message matching is exact, so OD WEEK and OD WEEKESS never mix.
    # Each policy row stores its own max_claims, so policies sold while it allowed 1 claim keep 1 (t126u: 2 claims for NEW policies).
    "weekess":  {"base": 11, "mults": [1, 2, 3],       "hours": 168, "message": "OD WEEKESS",  "max_claims": 2,
                 "max_doses": 21, "dose_cap": 21},
    # Retired: the earlier one-policy-per-tier versions (OD WEEK1/2/3). Not sold or matched any more (payments go
    # to unmatched for refund); existing rows keep their original terms (fixed 30/35, 60/70, 90/105 per claim).
    # Rows sold before the 2-claim week1 (max_claims = 1) keep their 16/20 payout: see LEGACY_PAYOUTS.
    "week1":    _week_tier(10, "OD WEEK1"),
    "week2":    _week_tier(20, "OD WEEK2"),
    "week3":    _week_tier(30, "OD WEEK3"),
    # 30-Day Monthly Flex (internal id monthly, message OD MONTHLY; formerly "30-day Xanax"): 40 / 80 / 120 Xanax = 1x / 2x / 3x
    # (3x added in t214u), payout 16/19 per claim x multiplier since t214u (16/20 before: see PAYOUT_VERSIONS) + loyalty,
    # max 4 claims at every multiplier, Xanax only. Hard cap of 85 covered Xanax doses
    # (does not scale with the multiplier), counted from the activation baseline including the overdosing doses.
    # Coverage ends at the earliest of 30 days, 85 doses or 4 claims. The cap is stored per row (policies.dose_cap,
    # set at registration), so monthly rows registered before the change (dose_cap 0) keep their old terms: no cap.
    # t196u: dose cap 60 -> 75, t197u: 75 -> 85, for NEW policies only. Rows sold at 60 or 75 store that dose_cap and keep it.
    "monthly":  {"base": 40, "mults": [1, 2, 3],       "hours": 720, "message": "OD MONTHLY",  "max_claims": 4,
                 "dose_cap": 85},
}
XANAX_TYPES = {"xanax1", "stack48", "stackcat", "fulljump", "weekprot", "weekess", "week1", "week2", "week3", "weekly", "monthly"}  # policies covering Xanax
SELLABLE_TYPES = [pid for pid, cfg in POLICIES.items() if not cfg.get("retired")]
# Payment messages are matched after normalize_message() (upper case), so the lookup keys are upper case too.
MESSAGE_TO_TYPE = {cfg["message"].upper(): pid for pid, cfg in POLICIES.items() if not cfg.get("retired")}
RETIRED_MESSAGES = {cfg["message"].upper(): pid for pid, cfg in POLICIES.items() if cfg.get("retired")}
# Old payment messages still accepted as aliases (Happy Jump Protection was "OD FULL" before "OD Happy Jump").
MESSAGE_ALIASES = {"OD FULL": "fulljump"}
MESSAGE_TO_TYPE.update(MESSAGE_ALIASES)
# Common misspellings of Ecstasy accepted for Single Ecstasy. The whole message must still match after normalize_message();
# the amount of Xanax sent (not the message) decides the 1x / 2x / 3x multiplier.
ECSTASY_MISSPELLINGS = ("ecstacy", "extasy", "extacy", "exstasy", "exstacy", "ecstazy", "ectasy", "ectacy", "ecstsy")
ECSTASY_MISSPELLED_MESSAGES = {"OD " + w.upper() for w in ECSTASY_MISSPELLINGS}
MESSAGE_TO_TYPE.update({m: "ecstasy" for m in sorted(ECSTASY_MISSPELLED_MESSAGES)})


def message_matches_policy(msg, policy_type):
    """True if msg is the policy's payment message (any letter case) or an accepted old alias of it."""
    m = normalize_message(msg)
    return bool(m) and MESSAGE_TO_TYPE.get(m) == policy_type

# Payouts per 1x multiplier, (Standard, Overdose X) - mirror standardPayout/odxPayout in index.html.
PAYOUTS = {
    "ecstasy": (22, 26), "vicodin": (30, 38), "lsd": (12, 16), "stack48": (11, 14),
    "fulljump": (7, 9), "weekly": (16, 20), "monthly": (16, 19), "xanax1": (36, 42), "weekprot": (31, 37), "weekess": (16, 20), "week1": (30, 35), "week2": (60, 70), "week3": (90, 105),
    "stackcat": (55, 80),  # 1x top tier only, t130u (shown as "up to" on the card); claims use STACKCAT_TIERS x the stored multiplier
}
# Per-row terms for policies whose terms changed after some were sold. Each policy row stores its own
# max_claims, so (type, max_claims) identifies the terms it was sold under.
# weekprot premiums before the base went from 10 to 18 -> the multiplier they were bought at. 10 / 20 / 30 do not
# overlap the current 18 / 36 / 54, so the premium alone identifies them. Without this, 20 // 18 = 30 // 18 = 1.
WEEKPROT_OLD_PREMIUMS = {10: 1, 20: 2, 30: 3}
# Price changes (t121u): Weekly Premium base 18 -> 20 (20 / 40 / 60), Weekly Essential base 10 -> 11 (11 / 22 / 33). Rows bought at an
# earlier price keep their terms and payout: the multiplier is stored on the row (policies.multiplier, written at registration and
# backfilled once for existing rows from these maps). 20 is ambiguous for weekprot (old 2x vs new 1x), so only the stored value decides.
WEEKPROT_V2_PREMIUMS = {18: 1, 36: 2, 54: 3}
WEEKESS_OLD_PREMIUMS = {10: 1, 20: 2, 30: 3}
LEGACY_PREMIUM_MULTS = {"weekprot": {**WEEKPROT_OLD_PREMIUMS, **WEEKPROT_V2_PREMIUMS}, "weekess": WEEKESS_OLD_PREMIUMS}
LEGACY_PAYOUTS = {("week1", 1): (16, 20)}  # old Weekly Premium (week1) v1: 1 claim, 16 / 20
# Payout versions stored per row (policies.payout_version), so changing PAYOUTS never changes what an existing policy pays
# (t197u). Weekly Premium: version 1 = 30 / 35 (every row sold before t197u), version 2 = 31 / 37. A row with no stored
# version (NULL) is read as version 1. New rows store PAYOUT_VERSION_CURRENT at registration. PAYOUTS holds the current terms.
# t214u: rate change for Single Xanax (33/39 -> 36/42), Single Ecstasy (20/26 -> 22/26), Monthly (16/20 -> 16/19) and the Full
# Happy Jump Ecstasy overdose (20/24 -> 22/26; its Xanax overdose stays 7/9). Same mechanism: version 1 = the terms every
# existing row was sold under (a one-time startup backfill pins it, see backfill_payout_versions_t214u), version 2 = new rows.
PAYOUT_VERSIONS = {"weekprot": {1: (30, 35), 2: (31, 37)},
                   "xanax1": {1: (33, 39), 2: (36, 42)},
                   "ecstasy": {1: (20, 26), 2: (22, 26)},
                   "monthly": {1: (16, 20), 2: (16, 19)},
                   "fulljump": {1: (7, 9), 2: (7, 9)}}   # Xanax overdose (unchanged); the Ecstasy overdose is versioned below
PAYOUT_VERSION_CURRENT = {"weekprot": 2, "xanax1": 2, "ecstasy": 2, "monthly": 2, "fulljump": 2}
# Full Happy Jump Ecstasy-overdose payout per payout_version (1x, (Standard, ODX)); multiplied by the row's multiplier.
FULLJUMP_ECSTASY_VERSIONS = {1: (20, 24), 2: (22, 26)}
# Catastrophic Stack Protection payout per tier, (Standard, Overdose X). Tier N = the Nth Xanax since
# activation caused the overdose. Mirror `tiers` on the stackcat card in index.html. This is the 1x ladder; the 2x ladder is
# twice it (10/14, 20/28, 40/56, 90/130).
STACKCAT_TIERS = [(8, 10), (15, 20), (30, 40), (55, 80)]   # 1x ladder for NEW rows (t130u); 2x = twice it
# Ladder versions stored per row (policies.tier_ladder). Existing rows (old 3-Xanax rows and rows sold at 4 / 7 under
# the previous ladder) are backfilled once with version 1, so changing the numbers never changes what they pay.
STACKCAT_LADDERS = {1: [(5, 7), (10, 14), (20, 28), (45, 65)], 2: STACKCAT_TIERS}
STACKCAT_LADDER_CURRENT = 2
PAYOUT_TIERS = {"stackcat": STACKCAT_TIERS}


def tier_ladder_for(policy):
    """Payout ladder (per dose, (Standard, ODX) at 1x) of a tiered policy row. Rows with no stored version are older
    rows and use version 1."""
    v = _policy_field(policy, "tier_ladder")
    return STACKCAT_LADDERS.get(int(v) if v is not None else 1, STACKCAT_LADDERS[1])
TIER_MANUAL_MAX_GAP = 600     # manual tiered claim: counters read > 10 min after the OD go to review
FULLJUMP_ECSTASY_PAYOUT = FULLJUMP_ECSTASY_VERSIONS[2]  # current terms = ecstasyPayout / ecstasyOdxPayout in index.html
# Which drug overdoses each policy covers.
POLICY_DRUGS = {
    "ecstasy": {"ecstasy"}, "vicodin": {"vicodin"}, "lsd": {"lsd"},
    "xanax1": {"xanax"}, "stack48": {"xanax"}, "stackcat": {"xanax"}, "weekprot": {"xanax"}, "weekess": {"xanax"}, "week1": {"xanax"}, "week2": {"xanax"}, "week3": {"xanax"}, "weekly": {"xanax"}, "monthly": {"xanax"}, "fulljump": {"xanax", "ecstasy"},
}
DRUGS = ("xanax", "ecstasy", "lsd", "vicodin")
CLAIM_DRUGS = DRUGS + ("other",)

# Torn overdose-event item names -> policy drug ids. Anything else is "other".
DRUG_ALIASES = {
    "xanax": "xanax", "ecstasy": "ecstasy", "lsd": "lsd", "vicodin": "vicodin",
    "cannabis": "other", "ketamine": "other", "opium": "other", "shrooms": "other",
    "speed": "other", "pcp": "other",
}
DRUG_ALIASES.update({w: "ecstasy" for w in ECSTASY_MISSPELLINGS})
DRUG_DISPLAY = {"xanax": "Xanax", "ecstasy": "Ecstasy", "lsd": "LSD", "vicodin": "Vicodin"}
NOT_AN_OD_EVENT = ("That doesn't look like a Torn overdose event. Paste the event from your Events page "
                   "(for example: 'You overdosed on some Xanax going to the hospital...' or "
                   "'You took some Xanax and downed a glass of water. ... You overdosed.').")
# t269u: manual claims must paste the overdose entry from the Events page. Real samples from the owner:
#   Events: "02:29:32 - 07/12/26 You overdosed on some Xanax from The $yndicate's armory going to the hospital for 83h 20m and losing 505 energy, 0 nerve and 3,800 happiness"
#   Log:    "02:29:32 - 07/12/26 You took some Xanax and downed a glass of water. A headache was followed by nausea and vomiting. You overdosed."
# t276u: the second wording is also how a forwarded overdose event reads in Events (owner's forwarded sample, ecstasy),
# so both wordings are accepted now. Text with no overdose sentence is still rejected.
LOG_NOT_EVENTS = "Please paste the overdose notification from your Events page, not your Log."   # no longer returned (t276u)
_RX_EVENTS_OD = re.compile(
    r"you overdosed on\s+(?:(?:[\d,]+\s*x|an?|some|one)\s+)?\S.*?\s+going to the hospital\s+for\s+\d", re.I)
_RX_LOG_OD = re.compile(r"\byou (?:have |had )?overdosed\b(?!\s+on\b)", re.I)
# t276u wording (b): "<taking the drug> ... You overdosed." Known taking sentences: Xanax and ecstasy (real samples).
_RX_B_TAKEN = re.compile(
    r"\byou\s+(?:took|popped|smoked|injected|snorted|dropped|ate|used|swallowed)\s+(?:(?:[\d,]+\s*x|an?|some|one|the)\s+)*"
    r"(?P<drug>[a-z]+(?:\s+[a-z]+)?)\b", re.I)


def _b_drug(text):
    """Drug named in a wording (b) overdose ("You took some Xanax ...", "You popped the ecstasy pill ..."), or None."""
    for m in _RX_B_TAKEN.finditer(text):
        words = m.group("drug").lower().split()
        for w in (words[0], words[-1]):
            w = w[:-1] if w.endswith("s") and w[:-1] in DRUG_ALIASES else w   # "ecstasy pills"
            if w in DRUG_ALIASES:
                return DRUG_ALIASES[w], w
    return None


def is_b_overdose(text):
    """True if text holds a wording (b) overdose: a drug-taking sentence and a later "You overdosed." (not "overdosed on")."""
    m = _RX_LOG_OD.search(text)
    return bool(m and _b_drug(text[:m.start()]))


def check_events_format(event_text):
    """None if the paste holds an Events overdose entry, in either wording:
      (a) "You overdosed on <qty> <drug> [from <source>] going to the hospital for <time> ..."
      (b) "You took some Xanax and downed a glass of water. ... You overdosed." / "You popped the ecstasy pill ..." (t276u)
    else NOT_AN_OD_EVENT."""
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(event_text or "")))).strip()
    if _RX_EVENTS_OD.search(text):
        return None
    if is_b_overdose(text):
        return None
    return NOT_AN_OD_EVENT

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
# Loyalty qualification = earned premium (Xanax paid) on completed, claim-free policies whose coverage ended in the
# last LOYALTY_WINDOW_DAYS days. Tiers are listed highest first:
# (qualifying premium needed in Xanax, bonus Xanax added per claim, tier name). Below the lowest tier = Base, no bonus.
LOYALTY_WINDOW_DAYS = 90
LOYALTY_TIERS = [(50, 2, "Gold"), (25, 1, "Silver")]
LOYALTY_BASE_NAME = "Base"
# One definition of a qualifying policy, shared by loyalty_at() and the qualifying-premium report. Params: end_time upper
# bound (`at`), end_time lower bound (`at` - window).
QUALIFYING_POLICY_SQL = """p.status IN ('active', 'expired') AND p.replaced = 0 AND p.test_mode = 0
             AND p.paid_at IS NOT NULL AND p.refund_status IS NULL AND p.claims_used = 0
             AND p.end_time > 0 AND p.end_time <= ? AND p.end_time >= ?
             AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.policy_id = p.id AND c.status != 'rejected')"""
# A policy counts as a sale (premium collected) once it was paid and activated and was not rejected, refunded or a
# test purchase. Replaced policies were sold too. Used by every financial metric report.
SOLD_POLICY_SQL = ("p.paid_at IS NOT NULL AND p.test_mode = 0 AND p.status IN ('active', 'expired', 'replaced') "
                   "AND p.refund_status IS NULL")
UNKNOWN_TIER = "unknown"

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
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024   # t203u: request bodies are small JSON; cap at 1 MB
# t327u: the client address and https come from the proxy in front of the app. Railway has exactly one proxy hop, which
# appends the real client address to X-Forwarded-For, so only the LAST entry is trusted (a client-supplied first entry is
# ignored). TRUSTED_PROXIES=0 trusts no proxy headers (server exposed directly); default 1.
try:
    TRUSTED_PROXIES = max(0, min(5, int(os.environ.get("TRUSTED_PROXIES", "1").strip() or "1")))
except ValueError:
    TRUSTED_PROXIES = 1
if TRUSTED_PROXIES:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=TRUSTED_PROXIES, x_proto=TRUSTED_PROXIES)
STATIC_DIR = os.path.join(BASE_DIR, "static")
# t327u: the only files served from static/ (the page's script and styles; strict CSP allows same-origin files only)
STATIC_FILES = {"app.js": "application/javascript", "od-referrals.js": "application/javascript",
                "tailwind.css": "text/css", "od-head.css": "text/css", "od-body.css": "text/css",
                "favicon.svg": "image/svg+xml"}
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
class _NotifyConnection(sqlite3.Connection):
    """t290u: a connection that remembers owner notifications queued inside a transaction and sends them only
    after that transaction commits (they are dropped on rollback)."""
    _notify_depth = 0

    def __enter__(self):
        self._notify_depth += 1
        return super().__enter__()

    def commit(self):
        super().commit()
        _notify_flush(self)

    def rollback(self):
        _notify_drop(self)
        super().rollback()

    def __exit__(self, exc_type, exc, tb):
        # sqlite3's context manager commits/rolls back internally without calling commit()/rollback(), so decide here.
        self._notify_depth = max(0, self._notify_depth - 1)
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            if exc_type is None and not self.in_transaction and self._notify_depth == 0:
                _notify_flush(self)
            elif exc_type is not None:
                _notify_drop(self)


def db():
    conn = sqlite3.connect(DB_PATH, timeout=15, factory=_NotifyConnection)
    conn.row_factory = sqlite3.Row
    return conn


def _add_columns(conn, table, columns):
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns:
        if name not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")



# ----------------------------------------------------------------------------- OIB-140: monitored customers
# Owner-only claim-history monitoring flags. Never exposed on customer-facing pages or public endpoints.
MONITORED_JERBEARSKY_KEY = "migration_flag_jerbearsky_4389958_v1"
MONITORED_NOTE_MAX = 300


def init_monitored_customers(conn):
    """Create monitored_customers and seed JerBearsky [4389958] once. The settings flag is written in the same
    transaction, so if the owner later unflags 4389958 a restart never re-flags them."""
    conn.execute("""CREATE TABLE IF NOT EXISTS monitored_customers (
        player_id   TEXT PRIMARY KEY,
        player_name TEXT,
        note        TEXT,
        flagged_at  INTEGER NOT NULL,
        updated_at  INTEGER
    )""")
    if get_setting(conn, MONITORED_JERBEARSKY_KEY):
        return
    now = int(time.time())
    conn.execute("""INSERT OR IGNORE INTO monitored_customers (player_id, player_name, note, flagged_at, updated_at)
                    VALUES ('4389958', 'JerBearsky', 'Monitor claim history', ?, ?)""", (now, now))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (MONITORED_JERBEARSKY_KEY,))


def _monitored_map(conn):
    try:
        rows = conn.execute("SELECT player_id, note FROM monitored_customers").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(r["player_id"]): r["note"] for r in rows}


def mark_monitored(conn, items, key="player_id"):
    """Add monitored / monitored_note to owner list rows (admin endpoints only)."""
    m = _monitored_map(conn)
    for it in items:
        pid = it.get(key)
        hit = pid is not None and str(pid) in m
        it["monitored"] = bool(hit)
        it["monitored_note"] = m.get(str(pid)) if hit else None
    return items


def _monitored_summary(conn, pid):
    rows = conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,)).fetchall()
    name = None
    for r in sorted(rows, key=lambda r: r["id"], reverse=True):
        if r["player_name"]:
            name = r["player_name"]
            break
    paid_policies = [r for r in rows if r["paid_at"] is not None]
    claims = conn.execute("SELECT status, drug, payout FROM claims WHERE player_id = ?", (pid,)).fetchall()
    by_status, by_drug, paid_xanax = {}, {}, 0
    for c in claims:
        st = c["status"] or "unknown"
        by_status[st] = by_status.get(st, 0) + 1
        dg = (c["drug"] or "unknown").lower()
        by_drug[dg] = by_drug.get(dg, 0) + 1
        if st == "paid":
            paid_xanax += int(c["payout"] or 0)
    return {"latest_name": name, "policy_count": len(paid_policies), "policy_rows": len(rows),
            "claim_count": len(claims), "claims_by_status": by_status, "claims_by_drug": by_drug,
            "paid_xanax": paid_xanax}


def list_monitored_customers(conn):
    try:
        rows = conn.execute("SELECT * FROM monitored_customers ORDER BY flagged_at, player_id").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        pid = str(r["player_id"])
        summ = _monitored_summary(conn, int(pid) if pid.isdigit() else pid)
        out.append({"player_id": pid, "player_name": summ["latest_name"] or r["player_name"],
                    "profile_url": _profile(pid), "note": r["note"], "flagged_at": r["flagged_at"],
                    "updated_at": r["updated_at"], **{k: v for k, v in summ.items() if k != "latest_name"}})
    return out


def _monitored_player_id(raw):
    s_ = str(raw if raw is not None else "").strip()
    if not re.fullmatch(r"[0-9]{1,10}", s_) or int(s_) <= 0:
        return None
    return str(int(s_))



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
        # t245u: the policy a payment was credited to; t247u: how the row was closed (dashboard / cli / auto re-check)
        _add_columns(conn, "unmatched_payments", [("policy_id", "INTEGER"), ("resolved_via", "TEXT")])
        # t276u: events forwarded to OompaX ("<name> sent you an event: ..."), one row per forwarded event id
        conn.execute("""
            CREATE TABLE IF NOT EXISTS forwarded_events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id    TEXT NOT NULL UNIQUE,
                sender_id   INTEGER,
                sender_name TEXT,
                event_time  INTEGER NOT NULL,      -- when it was forwarded
                od_time     INTEGER,               -- the inner (overdose) timestamp
                drug        TEXT,
                raw_text    TEXT,
                outcome     TEXT NOT NULL,         -- filed / merged / not_overdose / unmatched / needs_review / rejected / error
                reason      TEXT,
                claim_id    INTEGER,
                policy_id   INTEGER,
                created_at  INTEGER NOT NULL
            )""")
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('forwards_since', ?)", (str(int(time.time())),))
        # OIB-138: owner review of forwarded events (duplicate / dismissed / filed by hand / merged)
        _add_columns(conn, "forwarded_events", [("resolved_at", "INTEGER"), ("resolved_note", "TEXT"),
                                                 ("resolution", "TEXT"), ("resolved_via", "TEXT")])
        _add_columns(conn, "policies", [
            ("status", "TEXT"), ("paid_at", "INTEGER"), ("duration_hours", "INTEGER"), ("note", "TEXT"),
            ("has_overdose_x", "INTEGER NOT NULL DEFAULT 0"), ("test_mode", "INTEGER NOT NULL DEFAULT 0"),
            ("refund_status", "TEXT"), ("refunded_at", "INTEGER"),
            ("faction_id", "INTEGER"), ("faction_name", "TEXT"), ("odx_detected_at", "INTEGER"),
            ("loyalty_disabled", "INTEGER NOT NULL DEFAULT 0"),  # 1 = loyalty bonus does not apply to this row
            # Per-row dose cap (30-Day Monthly Flex 85 for new rows since t197u, 75 since t196u, 60 before; Weekly 21 and Catastrophic Stack 4 for rows sold since t127u):
            # 0 = no cap (all rows registered before the cap existed for their type).
            # doses_used = Xanax taken counter rise since the policy's baseline snapshot, updated on every poll.
            ("dose_cap", "INTEGER NOT NULL DEFAULT 0"), ("doses_used", "INTEGER"), ("doses_checked_at", "INTEGER"),
            # t425u: per-row Ecstasy dose cap (Happy Jump: 1 for new rows) and Ecstasy doses taken since the baseline snapshot.
            ("ecstasy_dose_cap", "INTEGER NOT NULL DEFAULT 0"), ("ecstasy_doses_used", "INTEGER"),
            ("end_reason", "TEXT"), ("cap_reached_at", "INTEGER"),
            # t428u: optional owner reason for a manual end of coverage (end_reason 'manual_end'). Owner dashboard only.
            ("manual_end_reason", "TEXT"), ("manual_ended_at", "INTEGER"),
            # Multiplier the policy was bought at (premium / base at registration); keeps old-price rows on their old terms.
            ("multiplier", "INTEGER"),
            # Metric snapshots (nullable; NULL = unknown for rows that predate them): the buyer's loyalty tier / qualifying
            # premium when the policy was activated (paid).
            ("loyalty_tier_at_purchase", "TEXT"), ("qualifying_premium_at_purchase", "INTEGER"),
            # Catastrophic Stack payout-ladder version the row was sold under (1 = 5/7..45/65, 2 = 8/10..55/80).
            # NULL = older row not yet backfilled; read as version 1.
            ("tier_ladder", "INTEGER"),
            # Per-row payout version for types in PAYOUT_VERSIONS (Weekly Premium 1 = 30/35, 2 = 31/37; t214u: Single Xanax, Single
            # Ecstasy, Monthly and the Full Happy Jump Ecstasy overdose, 1 = old rates, 2 = new). NULL = older row, read as 1.
            ("payout_version", "INTEGER"),
            # t222u: Overdose X source. has_overdose_x stays the EFFECTIVE flag (detected OR declared) that every payout, liability and
            # report path already reads. odx_declared = 1 when the buyer ticked "I have Overdose X" (only possible when the key could not
            # show perks); odx_source = 'detected' | 'declared' | 'none'. NULL = row from before t222u (read as detected / none from has_overdose_x).
            ("odx_declared", "INTEGER NOT NULL DEFAULT 0"), ("odx_source", "TEXT")])
        # OIB-154: owner-entered manual policies (Owner Dashboard). owner_manual = 1 marks them; manual_note is the
        # owner's optional note (owner only, never shown to customers); manual_entered_at = when it was entered.
        _add_columns(conn, "policies", [
            ("owner_manual", "INTEGER NOT NULL DEFAULT 0"), ("manual_note", "TEXT"), ("manual_entered_at", "INTEGER")])
        _add_columns(conn, "claims", [
            ("source", "TEXT"), ("drug", "TEXT"), ("od_count", "INTEGER"), ("window_start", "INTEGER"),
            ("od_time", "INTEGER"), ("payout", "INTEGER"), ("payout_json", "TEXT"), ("note", "TEXT"),
            ("reason", "TEXT"), ("reviewed_at", "INTEGER"), ("paid_at", "INTEGER"),
            ("manual_ack", "INTEGER NOT NULL DEFAULT 0"), ("manual_text", "TEXT"),
            ("verify_verdict", "TEXT"), ("verify_json", "TEXT"),
            # Metric snapshots: 1st/2nd/... claim on the policy, and the payout split into base + loyalty bonus.
            ("claim_ordinal", "INTEGER"), ("base_payout", "INTEGER"), ("loyalty_bonus", "INTEGER"),
            # Owner stats: the Xanax market price (whole $ per Xanax) at the moment the claim was marked paid, and the
            # $ equivalent of the payout at that price (payout * price). NULL = price unknown (claims paid before this
            # existed, or a lookup that failed). price_source is 'torn_api' (looked up) or 'manual' (owner override).
            ("xanax_price_usd", "INTEGER"), ("usd_value", "INTEGER"), ("price_source", "TEXT"),
            ("price_recorded_at", "INTEGER")])
        conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_policy ON claims(policy_id)")
        ensure_indexes(conn)
        ensure_claim_unique_index(conn)
        # Rows from before payment tracking were created instantly active.
        conn.execute("""UPDATE policies SET status = CASE WHEN replaced = 1 THEN 'replaced' ELSE 'active' END,
                               paid_at = created_at WHERE status IS NULL""")
        for legacy in LEGACY_DEFAULT_PAUSE_MESSAGES:
            conn.execute("UPDATE settings SET value = ? WHERE key = 'pause_message' AND value = ?",
                         (DEFAULT_PAUSE_MESSAGE, legacy))
        # t196u: Single Xanax rows from before duration_hours was stored (NULL) were sold with 1 hour of coverage, so pin
        # them to 1 before the generic backfill below copies the current definition (2 hours) into NULL rows.
        conn.execute("UPDATE policies SET duration_hours = 1 WHERE duration_hours IS NULL AND policy_type = 'xanax1'")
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
        backfill_multipliers(conn)
        backfill_metrics(conn)
        backfill_tier_ladders(conn)
        backfill_payout_versions(conn)
        backfill_payout_versions_t214u(conn)
        backfill_odx_source(conn)
        init_referral_schema(conn)
        init_testimonial_schema(conn)   # t340u
        init_visitor_schema(conn)   # t341u
        init_hj_refund_schema(conn)   # t368u
        backfill_paid_claim_prices(conn)   # t446u: unpriced paid claims -> configured Xanax price
        migrate_claim_1_ecstasy(conn)   # t465u: one-time fix, Claim #1 was an Ecstasy OD (not Xanax)
        init_monitored_customers(conn)   # OIB-140: claim-history monitoring flags (JerBearsky [4389958] seeded once)
        recheck_open_manual_claim_loyalty(conn)   # OIB-146: open manual/forwarded claims filed before loyalty used claim time
        ensure_snapshot_guards(conn)
        expire_due_policies(conn, int(time.time()))   # t202u: persist anything that lapsed while the app was down
        expire_unpaid(conn, int(time.time()))        # t204u: sunset registrations left unpaid for 24h while down
        recheck_unmatched_payments(conn, int(time.time()))   # t236u: re-read open unmatched rows with the current parser
        recover_misspelled_ecstasy_payments(conn, int(time.time()))
        migrate_xanax_price_860k(conn)
        migrate_xanax_price_870k(conn)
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


# One detected overdose (player, overdose counter value) can back at most one live claim. Denied claims are excluded, so
# the index only ever blocks a second pending / needs_review / paid claim for the same overdose.
CLAIM_UNIQUE_OD_SQL = ("CREATE UNIQUE INDEX IF NOT EXISTS ux_claims_player_od ON claims(player_id, od_count) "
                       "WHERE od_count IS NOT NULL AND status != 'rejected'")


def ensure_claim_unique_index(conn):
    """Create the one-claim-per-overdose unique index. If an existing database already holds duplicates, the index is
    skipped (logged) instead of stopping the app; the code-level guards still apply."""
    try:
        conn.execute(CLAIM_UNIQUE_OD_SQL)
        return True
    except sqlite3.IntegrityError as e:
        log.warning("ux_claims_player_od not created (existing duplicate claims for one overdose): %s", e)
        return False


def backfill_multipliers(conn):
    """One-time (settings flag) fill of policies.multiplier for rows that existed before it: every such row was bought at an earlier
    price, so the legacy maps apply (weekprot 20 = 2x, 18 = 1x, ...). Rows created afterwards store their multiplier at registration."""
    if get_setting(conn, "multiplier_backfill_done"):
        return
    for r in conn.execute("SELECT id, policy_type, premium FROM policies WHERE multiplier IS NULL").fetchall():
        m = policy_multiplier(r["policy_type"], r["premium"], legacy=True)
        if m is not None:
            conn.execute("UPDATE policies SET multiplier = ? WHERE id = ?", (m, r["id"]))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('multiplier_backfill_done', ?)", (str(int(time.time())),))


# t198u: database-level guard for the purchase baselines (policy_snapshots). An 'activation' snapshot is the official
# baseline every claim is verified against, so it can never be changed: UPDATE of an activation row aborts, and so does any
# INSERT (incl. INSERT OR REPLACE) for a policy that already has one. Fallback baselines (registration / poll) may still be
# replaced by the activation snapshot, as save_policy_snapshot intends. DELETE is NOT blocked: clear_player.py deletes a
# player's snapshots (before the policy rows) when the owner clears that player's test data.
SNAPSHOT_GUARD_SQL = [
    """CREATE TRIGGER IF NOT EXISTS trg_snapshot_activation_no_update
       BEFORE UPDATE ON policy_snapshots WHEN OLD.source = 'activation'
       BEGIN SELECT RAISE(ABORT, 'activation snapshot is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_snapshot_activation_no_replace
       BEFORE INSERT ON policy_snapshots
       WHEN EXISTS (SELECT 1 FROM policy_snapshots WHERE policy_id = NEW.policy_id AND source = 'activation')
       BEGIN SELECT RAISE(ABORT, 'activation snapshot is immutable'); END""",
]


def ensure_snapshot_guards(conn):
    for sql in SNAPSHOT_GUARD_SQL:
        conn.execute(sql)


def backfill_payout_versions(conn):
    """One-time (t197u): every Weekly Premium row that exists now was sold at 30 / 35, so pin it to payout version 1 before
    the 31 / 37 terms apply to new rows. Rows with no version are read as version 1 anyway; this makes it explicit."""
    if get_setting(conn, "payout_version_backfill_done"):
        return
    for ptype in PAYOUT_VERSIONS:
        conn.execute("UPDATE policies SET payout_version = 1 WHERE policy_type = ? AND payout_version IS NULL", (ptype,))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('payout_version_backfill_done', ?)", (str(int(time.time())),))


# t214u: types whose payouts changed in t214u. Their existing rows (sold, pending or unpaid) were all registered under the
# old terms, so they get payout_version 1 once, before any row registers under version 2.
T214U_REPRICED_TYPES = ("xanax1", "ecstasy", "monthly", "fulljump")


def backfill_payout_versions_t214u(conn):
    """One-time (settings flag): pin every existing Single Xanax / Single Ecstasy / Monthly / Full Happy Jump row with no stored
    payout_version to version 1 (the pre-t214u rates). NULL already reads as 1; this makes it explicit and permanent."""
    if get_setting(conn, "payout_version_backfill_t214u_done"):
        return
    for ptype in T214U_REPRICED_TYPES:
        conn.execute("UPDATE policies SET payout_version = 1 WHERE policy_type = ? AND payout_version IS NULL", (ptype,))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('payout_version_backfill_t214u_done', ?)",
                 (str(int(time.time())),))


def backfill_odx_source(conn):
    """One-time (settings flag, t222u): every policy that exists before self-declared Overdose X was possible got its flag from
    the key's perks, so rows with has_overdose_x = 1 are 'detected' and the rest 'none'. Behaviour does not change (the flag
    itself is untouched); this only fills the new column so owner views can show the source."""
    if get_setting(conn, "odx_source_backfill_done"):
        return
    conn.execute("UPDATE policies SET odx_source = CASE WHEN has_overdose_x = 1 THEN 'detected' ELSE 'none' END WHERE odx_source IS NULL")
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('odx_source_backfill_done', ?)", (str(int(time.time())),))


def policy_odx_source(policy):
    """'detected' | 'declared' | 'none' for a policy row (rows from before t222u have no stored source)."""
    v = _policy_field(policy, "odx_source")
    if v in ("detected", "declared", "none"):
        return v
    return "detected" if _policy_field(policy, "has_overdose_x", 0) else "none"


ODX_SOURCE_LABELS = {"detected": "detected from the player's key at purchase",
                     "declared": "self-declared by the player at purchase (not verified)",
                     "none": "not detected at purchase"}


def backfill_tier_ladders(conn):
    """One-time (settings flag): every Catastrophic Stack row that exists when the ladder changes was sold under ladder
    version 1, so store 1 on it. Rows registered afterwards store the current version at registration. Guarded so a later
    ladder change can never rewrite these rows."""
    if get_setting(conn, "tier_ladder_backfill_done"):
        return
    conn.execute("UPDATE policies SET tier_ladder = 1 WHERE policy_type = 'stackcat' AND tier_ladder IS NULL")
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('tier_ladder_backfill_done', ?)", (str(int(time.time())),))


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
    if s in ("active", "expired"):   # t202u: 'expired' is persisted by expire_due_policies; claimed / ended-by-time stay computed
        if r["claims_used"] >= r["max_claims"]:
            return "claimed"
        return "active" if r["end_time"] > now else "expired"
    return s or "expired"


def claimable(r, now):
    """A manual claim may be filed while covered, or up to 24h after coverage ended, if claims are left."""
    return (r["status"] in ("active", "expired") and r["claims_used"] < r["max_claims"]
            and r["end_time"] and now < r["end_time"] + CLAIM_GRACE)


END_REASON_LABELS = {"dose_cap": "Dose cap reached", "manual_end": "Ended manually", "max_claims": "Maximum claims used",
                     "duration": "Coverage period ended"}


def dose_info(r):
    """(dose_cap, doses_used, doses_remaining) for a policy row; (None, None, None) if it has no dose cap."""
    cap = int(_policy_field(r, "dose_cap", 0) or 0)
    if cap <= 0:
        return None, None, None
    used = _policy_field(r, "doses_used")
    if used is None:
        return cap, None, None  # no baseline snapshot yet
    used = int(used)
    return cap, used, max(0, cap - used)


def end_reason_of(r, now):
    """Why coverage ended: dose_cap / max_claims / duration, or None while covered (or not yet active)."""
    if r["status"] not in ("active", "expired"):
        return None
    if _policy_field(r, "end_reason") == "dose_cap":
        return "dose_cap"
    if _policy_field(r, "end_reason") == "manual_end":
        return "manual_end"
    if r["claims_used"] >= r["max_claims"]:
        return "max_claims"
    if r["end_time"] and r["end_time"] <= now:
        return "duration"
    return None


def status_label_of(r, st, now):
    label = STATUS_LABELS.get(st, st.title() if st else st)
    if st == "expired" and end_reason_of(r, now) == "dose_cap":
        label = "Ended (dose cap reached)"
    if st == "expired" and end_reason_of(r, now) == "manual_end":
        label = "Ended manually"
    return label


# t139u: player-facing policy names (display only; codes / DB values unchanged).
POLICY_DISPLAY_NAMES = {"xanax1": "Single Xanax", "ecstasy": "Single Ecstasy", "stackcat": "Energy Stack Protection",
                        "weekprot": "Weekly Premium", "weekess": "Weekly Essential", "fulljump": "Happy Jump Protection",
                        "monthly": "Monthly Protection"}


def policy_display_name(code):
    return POLICY_DISPLAY_NAMES.get(code, code)


# t339u: on-site renewal reminders in the customer's policy history (display only; renewing is a normal /api/register
# purchase at today's catalog price, so every purchase rule still applies on the server).
RENEW_SOON_MAX = 24 * 3600          # "expires soon": the last 24h of cover...
RENEW_SOON_FRACTION = 4             # ...or the last quarter of a shorter policy (2h Single Xanax: last 30 minutes)
RENEW_EXPIRED_WINDOW = 48 * 3600    # "expired recently": up to 48h after cover ended


def renewal_info(r, st, now, rows):
    """Reminder fields for one history row. rows = all of this player's policies (to spot a renewal already bought).
    reminder: 'expiring' | 'expired' | None. renewable: a Renew button may be shown (type still sold, no renewal pending)."""
    out = {"reminder": None, "renewable": False, "renewal_pending": False}
    end = int(r["end_time"] or 0)
    if not end or r["paid_at"] is None or st not in ("active", "expired", "claimed"):
        return out
    cfg = POLICIES.get(r["policy_type"]) or {}
    duration = int((r["duration_hours"] or cfg.get("hours") or 0) * 3600)
    soon = min(RENEW_SOON_MAX, duration // RENEW_SOON_FRACTION) if duration > 0 else RENEW_SOON_MAX
    if st == "active" and end - now <= soon:
        reminder = "expiring"
    elif st in ("expired", "claimed") and end <= now < end + RENEW_EXPIRED_WINDOW:
        reminder = "expired"
    else:
        return out
    newer = [status_of(x, now) for x in rows if x["id"] > r["id"] and x["player_id"] == r["player_id"]
             and x["policy_type"] == r["policy_type"]]
    if "active" in newer:
        return out                       # already renewed and covered
    out["reminder"] = reminder
    out["renewal_pending"] = "pending" in newer
    out["renewable"] = (not out["renewal_pending"] and r["policy_type"] in SELLABLE_TYPES
                        and not cfg.get("retired"))
    return out


def check_rules(conn, player_id, policy_type, now, exclude_id=None):
    """Return an error message if buying/activating policy_type now breaks a rule, else None."""
    rows = conn.execute("SELECT * FROM policies WHERE player_id = ? AND status = 'active'", (player_id,)).fetchall()
    live = [r for r in rows if r["id"] != exclude_id and status_of(r, now) == "active"]
    if policy_type == "ecstasy":
        # Full Happy Jump already covers the final Ecstasy: a second Ecstasy policy would insure the same dose twice.
        if any(r["policy_type"] == "fulljump" for r in live):
            return "You already have an active Happy Jump Protection policy, which covers the final Ecstasy."
        return None
    if policy_type not in XANAX_TYPES:
        return None  # Vicodin/LSD are independent
    others = [r for r in live if r["policy_type"] in XANAX_TYPES and r["policy_type"] != policy_type]
    if policy_type == "fulljump" and others:
        return "Happy Jump Protection is only available if you have no other Xanax policy active."
    longer = [r for r in others if POLICIES[r["policy_type"]]["hours"] > POLICIES[policy_type]["hours"]]
    if longer:
        return (f"You already have a longer Xanax policy active ({policy_display_name(longer[0]['policy_type'])}); "
                "a shorter one cannot replace it.")
    return None


def activate(conn, row, paid_at, now):
    """Turn a pending policy into an active one (rules applied now). Returns (ok, message)."""
    problem = check_rules(conn, row["player_id"], row["policy_type"], now, exclude_id=row["id"])
    was_paid = row["paid_at"] is not None   # t293u: re-confirming an already paid (rejected) policy is not a new sale
    if problem:
        # The Xanax was received, so record when: the policy shows up in the owner's refund list.
        conn.execute("UPDATE policies SET status = 'rejected', note = ?, paid_at = ? WHERE id = ?",
                     (problem, paid_at, row["id"]))
        log.warning("Policy %s paid but rejected: %s", row["id"], problem)
        if not was_paid:
            notify_refund_owed(conn, row["id"])   # t293u: sent after commit
        return False, problem
    conn.execute("""UPDATE policies SET status = 'replaced', replaced = 1
                    WHERE player_id = ? AND policy_type = ? AND status = 'active' AND id != ? AND end_time > ?""",
                 (row["player_id"], row["policy_type"], row["id"], now))
    hours = row["duration_hours"] or POLICIES[row["policy_type"]]["hours"]
    conn.execute("UPDATE policies SET status = 'active', paid_at = ?, end_time = ?, note = NULL WHERE id = ?",
                 (paid_at, paid_at + hours * 3600, row["id"]))
    # Metric snapshot at the moment of sale: the buyer's loyalty tier and qualifying premium (this policy excluded).
    qualifying, _ = loyalty_at(conn, row["player_id"], paid_at, exclude_policy=row["id"])
    conn.execute("UPDATE policies SET loyalty_tier_at_purchase = ?, qualifying_premium_at_purchase = ? WHERE id = ?",
                 (loyalty_tier_for(qualifying)[0], qualifying, row["id"]))
    if not was_paid:
        notify_policy_paid(conn, row["id"])   # t293u: policy purchased (paid); sent after commit
    return True, "activated"


def expire_due_policies(conn, now=None):
    """t202u: persist 'expired' on every paid, active policy whose coverage has ended (end_time reached; a dose cap moves
    end_time to the moment the cap was hit). Idempotent. Uses only each row's stored end_time (paid_at + its own
    duration_hours, or the dose-cap time), so terms, payout_version and snapshots are never touched. 'expired' stays a
    "sold and valid" state: late overdose detection, the 24h manual-claim window, loyalty, referrals and financial
    reports all treat ('active', 'expired') alike, and 'claimed' (all claims used) stays a computed state because a denied
    claim gives a claim back. Returns the ids that were expired."""
    now = int(now if now is not None else time.time())
    ids = [r["id"] for r in conn.execute("""SELECT id FROM policies WHERE status = 'active' AND paid_at IS NOT NULL
                                            AND end_time IS NOT NULL AND end_time > 0 AND end_time <= ?""", (now,))]
    if ids:
        conn.execute(f"UPDATE policies SET status = 'expired' WHERE status = 'active' AND id IN ({','.join('?' * len(ids))})", ids)
        log.info("Expired %d polic%s whose coverage ended", len(ids), "y" if len(ids) == 1 else "ies")
    return ids


def ensure_policies_expired(now=None):
    """On-access / timer entry point: a cheap read first, a write only when something is due. Never raises."""
    now = int(now if now is not None else time.time())
    try:
        conn = db()
        try:
            if conn.execute("""SELECT 1 FROM policies WHERE status = 'active' AND paid_at IS NOT NULL AND end_time > 0
                               AND end_time <= ? LIMIT 1""", (now,)).fetchone():
                with conn:
                    expire_due_policies(conn, now)
            if conn.execute("""SELECT 1 FROM policies WHERE status = 'pending' AND paid_at IS NULL AND created_at <= ?
                               LIMIT 1""", (now - PENDING_TTL,)).fetchone():   # t204u
                with conn:
                    expire_unpaid(conn, now)
        finally:
            conn.close()
    except Exception:
        log.exception("Policy expiry check failed")


# t204u: sunset of never-paid policies.
# A registration stays 'pending' for PENDING_TTL (24h). Once created_at + 24h has passed it is persisted as 'unpaid'
# (label "Unpaid"), which is its terminal status: the policy was never paid, so it is NOT the paid 'expired' state
# (paid 'expired' counts like 'active' for loyalty, referrals, financials and liability). 'unpaid' rows have
# paid_at NULL and are kept, never deleted. They are left out of the customer history, the owner pending list and
# the default owner Policies list (the existing "Unpaid" policy-status filter still lists them). A payment sent more
# than 24h after registering never matches an 'unpaid' row (the match window is the same 24h), so it is recorded as an
# unmatched payment for owner review; the owner's CLI `confirm` can still activate an 'unpaid' row deliberately.
def expire_unpaid(conn, now):
    """Sunset pending registrations older than 24h as 'unpaid'. Idempotent. Returns the ids that were sunset."""
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM policies WHERE status = 'pending' AND paid_at IS NULL AND created_at <= ?", (now - PENDING_TTL,))]
    if ids:
        conn.execute(f"UPDATE policies SET status = 'unpaid' WHERE status = 'pending' AND id IN ({','.join('?' * len(ids))})", ids)
        log.info("Sunset %d unpaid polic%s older than 24h", len(ids), "y" if len(ids) == 1 else "ies")
    return ids


# ----------------------------------------------------------------------------- loyalty and payouts
def claim_split(payout, payout_json):
    """(base payout, loyalty bonus) of a claim from its stored payout breakdown; (None, None) if unknown.
    An owner-set override replaces the whole amount, so it is recorded as all base (bonus 0)."""
    if payout is None:
        return None, None
    try:
        bd = json.loads(payout_json) if payout_json else None
    except (TypeError, ValueError):
        bd = None
    if not isinstance(bd, dict):
        return None, None
    payout = int(payout)
    if bd.get("override") is not None:
        return payout, 0
    if "loyalty_bonus" not in bd:
        return None, None
    bonus = max(0, min(int(bd.get("loyalty_bonus") or 0), payout))
    return payout - bonus, bonus


def stamp_claim(conn, claim_id):
    """Record the claim's ordinal on its policy (1st, 2nd, ...; denied claims do not count) and its payout split into
    base + loyalty bonus. Call after every write of a claim's payout. The ordinal is set once."""
    r = conn.execute("SELECT id, policy_id, payout, payout_json, claim_ordinal FROM claims WHERE id = ?",
                     (claim_id,)).fetchone()
    if r is None:
        return
    ordinal = r["claim_ordinal"]
    if ordinal is None:
        ordinal = 1 + conn.execute(
            "SELECT COUNT(*) FROM claims WHERE policy_id = ? AND id < ? AND status != 'rejected'",
            (r["policy_id"], r["id"])).fetchone()[0]
    base, bonus = claim_split(r["payout"], r["payout_json"])
    conn.execute("UPDATE claims SET claim_ordinal = ?, base_payout = ?, loyalty_bonus = ? WHERE id = ?",
                 (ordinal, base, bonus, claim_id))


def backfill_metrics(conn):
    """Idempotent: fill the metric columns on rows that predate them, only where they can be derived.
    claim ordinal = position among the policy's earlier non-denied claims;
    base payout / loyalty bonus from the stored payout breakdown. The buyer's tier at purchase cannot be
    reconstructed (it was never recorded, and loyalty used a different rule before), so it stays NULL = unknown."""
    seen = {}
    for r in conn.execute("""SELECT id, policy_id, status, payout, payout_json, claim_ordinal, base_payout, loyalty_bonus
                             FROM claims ORDER BY policy_id, id""").fetchall():
        earlier = seen.get(r["policy_id"], 0)
        if r["claim_ordinal"] is None:
            conn.execute("UPDATE claims SET claim_ordinal = ? WHERE id = ?", (earlier + 1, r["id"]))
        if r["status"] != "rejected":
            seen[r["policy_id"]] = earlier + 1
        if r["loyalty_bonus"] is None and r["payout"] is not None:
            base, bonus = claim_split(r["payout"], r["payout_json"])
            if bonus is not None:
                conn.execute("UPDATE claims SET base_payout = ?, loyalty_bonus = ? WHERE id = ?", (base, bonus, r["id"]))


def loyalty_tier_for(premium):
    """(tier name, bonus Xanax per claim) for a qualifying-premium total."""
    for need, bonus, name in LOYALTY_TIERS:
        if premium >= need:
            return name, bonus
    return LOYALTY_BASE_NAME, 0


def loyalty_next_tier(premium):
    """(name, premium needed) of the next tier above `premium`, or None at the top tier."""
    higher = [(need, name) for need, _, name in LOYALTY_TIERS if need > premium]
    if not higher:
        return None
    need, name = min(higher)
    return name, need


def loyalty_at(conn, player_id, at, exclude_policy=None):
    """(qualifying premium in Xanax over the 90 days up to `at`, bonus Xanax per claim).

    A policy qualifies when it was bought and paid for, activated, and its coverage is over (end_time passed, or
    the dose cap ended it early), with no claim on it. Qualifying premium = sum of the stored premium (the Xanax
    actually paid) over those policies whose end_time falls in [at - 90 days, at]. Not counted: policies still in
    coverage, replaced by a re-buy, rejected/refunded, never paid (pending/unpaid), owner test purchases, and any
    policy with a claim (a denied claim does not count as a claim: the policy gets its claim back)."""
    qualifying = conn.execute(
        f"""SELECT COALESCE(SUM(p.premium), 0) FROM policies p
           WHERE p.player_id = ? AND {QUALIFYING_POLICY_SQL} AND p.id != ?""",
        (player_id, at, at - LOYALTY_WINDOW_DAYS * 86400, exclude_policy or -1)).fetchone()[0]
    return int(qualifying), loyalty_tier_for(int(qualifying))[1]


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


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def tier_label(tier):
    return f"Tier {tier} ({_ordinal(tier)} Xanax)" if tier else "Tier unknown"


def premium_options(cfg):
    """Premium (Xanax) for each sellable multiplier of a policy type, as [(multiplier, premium)] in multiplier order.
    Normally base x multiplier; a type with "premiums" (Catastrophic Stack: 1x = 4, 2x = 7) lists them explicitly."""
    table = cfg.get("premiums")
    return [(m, int(table[m]) if table else cfg["base"] * m) for m in cfg["mults"]]


def _registered_multiplier(ptype, premium):
    """Multiplier stored on a NEW row at registration: from the explicit premium table when the type has one (Catastrophic
    Stack), else derived from the premium."""
    cfg = POLICIES[ptype]
    if cfg.get("premiums"):
        for m, p in cfg["premiums"].items():
            if int(p) == int(premium):
                return m
        return 1
    return policy_multiplier(ptype, premium)


def policy_multiplier(ptype, premium, legacy=False):
    """Multiplier a policy was bought at. Rows normally store it (policies.multiplier); this derives it for rows without one:
    premium // base, or 1 for fixed-payout types. Premiums of earlier price points (LEGACY_PREMIUM_MULTS) map to their old
    multiplier unless they are a current price (weekprot 20 = 1x now). legacy=True is the one-time backfill of rows that
    existed before the change, where every premium belongs to the old prices. A type with explicit "premiums" maps the premium
    to its multiplier (Catastrophic Stack 4 -> 1, 7 -> 2; the earlier 3 -> 1)."""
    cfg = POLICIES.get(ptype)
    if cfg is None:
        return None
    premium = int(premium)
    if cfg.get("fixed_payout"):
        return 1
    if cfg.get("premiums"):
        for m, p in cfg["premiums"].items():
            if int(p) == premium:
                return m
        return 1  # sold at an earlier price (stackcat 3): 1x terms
    old = LEGACY_PREMIUM_MULTS.get(ptype, {})
    if premium in old and (legacy or premium not in [cfg["base"] * m for m in cfg["mults"]]):
        return old[premium]
    return max(1, premium // cfg["base"])


def calc_payout(conn, policy, drug, at, odx=None, tier=None):
    """Server-side payout for one claim. Returns (total, breakdown dict).
    `odx` is an optional owner override (True/False); otherwise the purchase flag is used.
    `tier` (1..4) is used by tiered policies (Catastrophic Stack Protection); an unknown tier pays 0
    until the owner approves with a tier or payout. The breakdown always includes both the standard
    and Overdose X totals."""
    ptype = policy["policy_type"]
    base = POLICIES[ptype]["base"]
    mult = _policy_field(policy, "multiplier")
    if mult is None:
        mult = policy_multiplier(ptype, policy["premium"])
    mult = int(mult)
    policy_odx = bool(_policy_field(policy, "has_overdose_x", 0))
    use_odx = policy_odx if odx is None else bool(odx)
    fulljump_ecstasy = ptype == "fulljump" and drug == "ecstasy"
    tiers = PAYOUT_TIERS.get(ptype)
    if tiers:
        tiers = tier_ladder_for(policy)  # per-row ladder version (grandfathered rows keep the ladder they were sold under)
    tier_ok = False
    if tiers:
        tier = to_int(tier) if tier is not None else None
        tier_ok = tier is not None and 1 <= tier <= len(tiers) and drug in POLICY_DRUGS[ptype]
        if not tier_ok:
            tier = None
        std, odx_amt = tiers[tier - 1] if tier_ok else (0, 0)
    else:
        tier = None
        std, odx_amt = FULLJUMP_ECSTASY_PAYOUT if fulljump_ecstasy else PAYOUTS[ptype]
        if ptype in PAYOUT_VERSIONS:  # per-row payout version (grandfathered rows keep the terms they were sold under)
            ver = int(_policy_field(policy, "payout_version", 1) or 1)
            vers = FULLJUMP_ECSTASY_VERSIONS if fulljump_ecstasy else PAYOUT_VERSIONS[ptype]
            std, odx_amt = vers.get(ver, vers[1])
        std, odx_amt = LEGACY_PAYOUTS.get((ptype, _policy_field(policy, "max_claims")), (std, odx_amt))
    per = odx_amt if use_odx else std
    qualifying, bonus = loyalty_at(conn, policy["player_id"], at, exclude_policy=policy["id"])
    clean_bonus = bonus
    if not POLICIES[ptype].get("loyalty", True):
        bonus = 0  # e.g. Xanax 1 Dose / new Ecstasy: loyalty never adds to it (it still counts toward others' tiers)
    if ptype == "ecstasy" and not _policy_field(policy, "loyalty_disabled", 0):
        bonus = clean_bonus  # Ecstasy rows registered before loyalty was turned off keep their loyalty bonus
    if tiers and not tier_ok:
        bonus = 0  # nothing to pay until the owner sets the tier
    total = per * mult + bonus
    std_total = std * mult + bonus
    odx_total = odx_amt * mult + bonus
    odx_at = _policy_field(policy, "odx_detected_at") or (_policy_field(policy, "created_at") if policy_odx else None)
    return total, {
        "policy_type": ptype, "drug": drug, "premium": policy["premium"], "multiplier": mult,
        "payout_kind": "overdose_x" if use_odx else "standard", "per_multiplier": per,
        "fulljump_ecstasy": fulljump_ecstasy, "base_total": per * mult,
        "loyalty_qualifying_premium": qualifying, "loyalty_tier": loyalty_tier_for(qualifying)[0],
        "loyalty_bonus": bonus, "total": total,
        "has_overdose_x": use_odx, "odx_at_purchase": policy_odx, "odx_detected_at": odx_at,
        "odx_source": policy_odx_source(policy),
        "odx_source_label": ("detected at purchase" if policy_odx_source(policy) == "detected" else
                             "self-declared at purchase" if policy_odx_source(policy) == "declared" else "not detected at purchase"),
        "odx_override": None if odx is None else use_odx,
        "standard_total": std_total, "odx_total": odx_total,
        "faction_id_at_purchase": _policy_field(policy, "faction_id"),
        "faction_name_at_purchase": _policy_field(policy, "faction_name"),
        "tiered": bool(tiers), "tier": tier, "tier_label": tier_label(tier) if tiers else None,
        "formula": (f"{tier_label(tier)}: {per}{' (Overdose X)' if use_odx else ''}"
                               f"{' x ' + str(mult) if mult != 1 else ''} + {bonus} loyalty = {total}"
                    if tiers and tier_ok else
                    "Tier unknown: owner sets tier 1-4 (or a payout) on approve = 0" if tiers else
                    f"{per} x {mult}{' (Happy Jump Protection Ecstasy)' if fulljump_ecstasy else ''}"
                    f"{' (Overdose X)' if use_odx else ''} + {bonus} loyalty = {total}"),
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
        raise TornError("Custom API Key must be 16 letters/numbers.")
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
        err = TornError(f"Torn API error: {e.get('error', e) if isinstance(e, dict) else e}")
        if isinstance(e, dict) and isinstance(e.get("code"), int):
            err.torn_code = e["code"]   # t319u: kept for plain-language hints; message unchanged
        raise err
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


# ----------------------------------------------------------------------------- key access level (t131u)
# t222u: customers may use a Public key (Overdose X is then declared, not detected). Owner access still needs a Minimal+ key.
OWNER_PUBLIC_KEY_MESSAGE = ("Owner access needs a Minimal API key. A Public key is not enough to open the owner dashboard. "
                            "Please use a Minimal key in Torn (Settings → API Keys) and try again.")
CUSTOM_KEY_MESSAGE = ("This Custom API Key cannot read the data OD Insurance needs (it must allow at least basic and profile). "
                      "Please use a Custom API Key (Torn Settings → API Keys) and try again.")
ODX_DECLARE_REFUSED_MESSAGE = "Your key shows no Overdose X perk, so Standard payouts apply."
KEY_CHECK_FAILED_MESSAGE = ("Could not verify your Custom API Key's access level with Torn right now. "
                            "Please try again in a moment.")
# Player keys are only used for v1 user selections basic, perks and profile. basic and profile are Public; perks is Minimal.
# t222u: Public keys are accepted (identity + faction only). They cannot read perks, so Overdose X cannot be detected from them and
# the buyer declares it (see register). Custom keys need basic + profile; perks is read only if the key allows it.
PLAYER_KEY_SELECTIONS = ("basic", "profile")
PERKS_SELECTION = "perks"
_ACCESS_BY_LEVEL = {1: "public", 2: "minimal", 3: "limited", 4: "full"}
_ACCESS_BY_TYPE = {"public only": "public", "public": "public", "minimal access": "minimal",
                   "limited access": "limited", "full access": "full", "custom": "custom"}


class KeyAccessError(TornError):
    """The key's access level is too low (Public) or could not be checked. .status is the HTTP status to return."""
    def __init__(self, message, status=403):
        super().__init__(message)
        self.status = status


def _parse_key_info(data):
    """(access_kind, selections_user or None) from a v2 /key/info response
    {"info": {"access": {"level": 3, "type": "Limited Access"}, "selections": {"user": [...]}, ...}}.
    access_kind is one of public/minimal/limited/full/custom, or None if it could not be read."""
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        return None, None
    access = info.get("access")
    kind = None
    if isinstance(access, dict):
        t = str(access.get("type") or "").strip().lower()
        kind = _ACCESS_BY_TYPE.get(t)
        if kind is None and t:
            for word, k in (("custom", "custom"), ("full", "full"), ("limited", "limited"),
                            ("minimal", "minimal"), ("public", "public")):
                if word in t:
                    kind = k
                    break
        if kind is None:
            try:
                kind = _ACCESS_BY_LEVEL.get(int(access.get("level")))
            except (TypeError, ValueError):
                kind = None
    sels = info.get("selections")
    user_sels = None
    if isinstance(sels, dict) and isinstance(sels.get("user"), list):
        user_sels = {str(x).strip().lower() for x in sels["user"]}
    return kind, user_sels


def _key_access(api_key):
    """(access kind, selections the key can read for 'user' or None) from Torn API v2 /key/info.
    Raises KeyAccessError: 400 if Torn rejects the key itself, 503 if the check could not be completed (network / Torn error /
    unreadable response). Never stores or logs the key."""
    try:
        data = torn_request(f"{TORN_V2}/key/info", {}, api_key)
    except TornError as e:
        msg = str(e)
        low = msg.lower()
        if low.startswith("api key must be") or low.startswith("custom api key must be") or "incorrect key" in low:
            raise KeyAccessError(msg, 400)  # Torn rejected the key itself (same wording as before)
        # Network error, timeout, Torn outage/maintenance, rate limit, unreadable response:
        # fail safely. The key is not let through unchecked.
        raise KeyAccessError(KEY_CHECK_FAILED_MESSAGE, 503)
    kind, user_sels = _parse_key_info(data)
    if kind is None:
        raise KeyAccessError(KEY_CHECK_FAILED_MESSAGE, 503)
    return kind, user_sels


def key_can_read_perks(kind, user_sels):
    """True when a key of this access level may request the `perks` selection (Minimal, Limited, Full, or a Custom key that
    lists perks). Public keys and Custom keys without perks cannot."""
    if kind in ("minimal", "limited", "full"):
        return True
    return kind == "custom" and bool(user_sels) and PERKS_SELECTION in user_sels


class AccessKind(str):
    """The access kind string returned by check_player_key_access, carrying the user selections a Custom key lists (.selections)."""
    selections = None


def check_player_key_access(api_key):
    """Check a player's key with Torn API v2 /key/info. Public keys are accepted (t222u). Custom keys must be able to read
    the basic and profile selections the app needs. Returns the access kind (public, minimal, limited, full or custom).
    Raises KeyAccessError: 403 for a refused custom key, 400 if Torn rejects the key itself, 503 if the check could not be
    completed. Never stores or logs the key."""
    kind, user_sels = _key_access(api_key)
    if kind == "custom":
        if user_sels is None:
            raise KeyAccessError(KEY_CHECK_FAILED_MESSAGE, 503)
        if not set(PLAYER_KEY_SELECTIONS) <= user_sels:
            raise KeyAccessError(CUSTOM_KEY_MESSAGE, 403)
    out = AccessKind(kind)
    out.selections = user_sels
    return out


def torn_error_status(e, default=400):
    return getattr(e, "status", default)


class KeyUser(tuple):
    """(player_id, name, has_overdose_x, (faction_id, faction_name)) for a validated player key, plus .access (public / minimal /
    limited / full / custom) and .perks_read (True when Overdose X could be read from the key's perks, False for Public keys,
    Custom keys without perks, or when the perks read failed and was skipped). Unpacks as the plain 4-tuple.
    t273u: .perks_refused is True when Torn itself refused the perks read (error 16, access level not high enough)."""
    def __new__(cls, player_id, name, odx, faction, access="minimal", perks_read=True, perks_refused=False):
        self = super().__new__(cls, (player_id, name, odx, faction))
        self.access = access
        self.perks_read = perks_read
        self.perks_refused = perks_refused
        return self


def user_access(u):
    """(access, perks_read) of a torn_user() result; a plain 4-tuple (older callers / test doubles) counts as a perks-reading Minimal key."""
    return getattr(u, "access", "minimal"), bool(getattr(u, "perks_read", True))


def torn_user(api_key):
    """Return a KeyUser: (player_id, name, has_overdose_x, (faction_id, faction_name)) for a player's key.
    The key's access level is checked first (t222u: Public keys are accepted). `perks` is only requested when the key can read
    it; has_overdose_x is then detected from the perks, otherwise False (the buyer declares it, see register). If the perks
    read fails unexpectedly the lookup falls back to basic + profile instead of failing the validation."""
    kind = check_player_key_access(api_key)   # t273u: any key level; the owner comes from basic/profile
    perks_ok = key_can_read_perks(kind, getattr(kind, "selections", None))
    perks_refused = False
    try:
        data = torn_get("basic,perks,profile" if perks_ok else "basic,profile", api_key)
    except TornError as e:
        low = str(e).lower()
        if not perks_ok or "incorrect key" in low or low.startswith("api key must be") or low.startswith("custom api key must be"):
            raise
        # t273u: Torn error 16 "Access level of this key is not high enough" (perks needs Minimal): perks unavailable, no crash.
        perks_refused = "access level" in low and "not high enough" in low
        log.warning("Torn perks read failed (%s%s); falling back to basic + profile", type(e).__name__,
                    ", access level too low" if perks_refused else "")
        perks_ok = False
        data = torn_get("basic,profile", api_key)
    if "player_id" not in data:
        raise TornError("Unexpected response from the Torn API.")
    odx = has_overdose_x(data) if perks_ok else False
    return KeyUser(int(data["player_id"]), data.get("name"), odx, parse_faction(data), str(kind), perks_ok, perks_refused)


def odx_declarable_for(ku):
    """t273u: the "I have Overdose X" declaration is only for Custom API Keys (and Minimal/Limited/Full keys) that could not
    show perks. A Public API Key can never declare Overdose X. A plain tuple (test doubles) keeps the older rule."""
    access, perks_read = user_access(ku)
    if perks_read or access in ("public", "keyless"):
        return False
    return True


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
    info["odx_source"] = policy_odx_source(policy)
    if not _policy_field(policy, "has_overdose_x"):
        return True, None, info
    if info["odx_source"] == "declared":
        # t222u: a self-declared Overdose X (Public key, or a key that could not show perks) cannot be verified by the app, so
        # the claim is held for the owner, who checks the player's faction perk and approves with odx=on or odx=off.
        info["odx_check"] = "declared_unverified"
        return False, "Overdose X was self-declared at purchase and is not verified", info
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
    osrc = breakdown.get("odx_source")
    if breakdown.get("odx_at_purchase") and osrc == "declared":
        src = "SELF-DECLARED at purchase, not verified"
    elif breakdown.get("odx_at_purchase"):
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
    elif check == "declared_unverified":
        parts.append("the player declared Overdose X without a key that shows perks: check the faction perk in Torn, "
                     "then approve with odx=on or odx=off")
    std, ox = breakdown.get("standard_total"), breakdown.get("odx_total")
    if std is not None and ox is not None and std != ox:
        parts.append(f"standard payout {std} / Overdose X {ox}")
    return ". ".join(parts) + "."


def _clean_owner_key(value):
    """t319u: trim whitespace, BOM/zero-width characters, surrounding quotes and a pasted 'TORN_OWNER_KEY=' prefix."""
    v = str(value or "")
    for ch in ("\ufeff", "\u200b", "\u200c", "\u200d", "\u2060"):
        v = v.replace(ch, "")
    v = v.strip()
    if v.upper().startswith("TORN_OWNER_KEY="):
        v = v.split("=", 1)[1].strip()
    for _ in range(2):
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
            for ch in ("\ufeff", "\u200b"):
                v = v.replace(ch, "")
            v = v.strip()
    return v


def _owner_key_raw():
    """(cleaned key or '', source) where source is 'TORN_OWNER_KEY', 'owner_key.txt' or None. Never logged."""
    env = _clean_owner_key(os.environ.get("TORN_OWNER_KEY", ""))
    if env:
        return env, "TORN_OWNER_KEY"
    if os.path.exists(OWNER_KEY_FILE):
        try:
            with open(OWNER_KEY_FILE, encoding="utf-8-sig") as f:
                key = _clean_owner_key(f.read())
        except (OSError, UnicodeDecodeError):
            return "", "owner_key.txt"
        if key:
            return key, "owner_key.txt"
    return "", None


def load_owner_key():
    return _owner_key_raw()[0] or None


def owner_key_diagnostic():
    """t319u: safe description of the owner key: source, length, format check. Never the key or any character of it."""
    key, source = _owner_key_raw()
    if not key:
        return {"source": None, "length": 0, "format_ok": False,
                "text": "no owner key set (TORN_OWNER_KEY missing or empty, no owner_key.txt)"}
    fmt = bool(re.fullmatch(r"[A-Za-z0-9]{16}", key))
    where = f"from {source}"
    if fmt:
        text = f"owner key {where}: 16 characters, looks like a Torn key"
    else:
        text = f"owner key {where}: {len(key)} characters, not the 16-letter Torn format — re-paste it"
    return {"source": source, "length": len(key), "format_ok": fmt, "text": text}


TORN_KEY_HINTS = {   # t319u
    2: "wrong or deleted key — re-paste it or create a new one",
    16: "access level too low — the owner key needs Limited Access (the payment/OD checks read your events)",   # t323u: events needs Limited; Minimal is only enough to log in
    10: "the key's owner is in federal jail",
    13: "the key's owner is inactive",
    18: "the key is paused — unpause it in Torn API settings or create a new one",
}


def torn_key_hint(e):
    code = getattr(e, "torn_code", None)
    if code in TORN_KEY_HINTS:
        return f"Torn error {code}: {TORN_KEY_HINTS[code]}"
    t = _poll_error_type(e)
    if t == "owner_key_invalid":
        return "Torn error 2: " + TORN_KEY_HINTS[2]
    if t == "owner_key_access":
        return "Torn error 16: " + TORN_KEY_HINTS[16]
    return None


# Xanax market price, for the owner stats only. Source: Torn API v2 `market/206/itemmarket` (item market listings),
# using the LOWEST current listing price (the price at which a Xanax can be bought right now); if there are no
# listings, the item's `average_price` from the same response. Called server-side with the owner key only (shares
# the 30/min owner budget), never sent to the browser. The result is cached for XANAX_PRICE_TTL seconds. Any failure
# returns None: the caller records "price unknown" and the payout is never blocked.
XANAX_ITEM_ID = 206
XANAX_PRICE_TTL = 300
_xanax_price_cache = {"price": None, "at": 0.0}
_xanax_price_lock = threading.Lock()


def _parse_xanax_price(data):
    im = data.get("itemmarket") if isinstance(data, dict) else None
    if not isinstance(im, dict):
        return None
    prices = [l.get("price") for l in (im.get("listings") or []) if isinstance(l, dict)]
    prices = [int(x) for x in prices if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0]
    if prices:
        return min(prices)
    avg = (im.get("item") or {}).get("average_price") if isinstance(im.get("item"), dict) else None
    return int(avg) if isinstance(avg, (int, float)) and not isinstance(avg, bool) and avg > 0 else None


def fetch_xanax_price(now=None):
    """Current Xanax price in whole $ (cached ~5 min), or None if it can't be determined."""
    t = time.time() if now is None else now
    with _xanax_price_lock:
        if _xanax_price_cache["price"] is not None and 0 <= t - _xanax_price_cache["at"] < XANAX_PRICE_TTL:
            return _xanax_price_cache["price"]
    key = load_owner_key()
    if not key:
        return None
    try:
        data = torn_request(f"{TORN_V2}/market/{XANAX_ITEM_ID}/itemmarket", {"limit": 20}, key, owner_budget=True,
                            budget_timeout=0)
        price = _parse_xanax_price(data)
    except Exception:  # TornError, network, parsing: never let a price lookup affect a payout
        return None
    if price is not None:
        with _xanax_price_lock:
            _xanax_price_cache.update(price=price, at=t)
    return price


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
_RX_SENT_YOU = re.compile(   # t236u: "Name sent you 2x Xanax with the message: OD XANAX1"
    r"^(?P<sender>.+?) sent you (?P<qty>[\d,]+\s*x|an?|some|one) (?P<item>.+?)"
    r"(?:\s+with the message:?\s*(?P<msg>.*))?$", re.I | re.S)


def normalize_message(msg):
    msg = re.sub(r"\s+", " ", html.unescape(msg or "")).strip()
    msg = msg.strip("\"'\u201c\u201d\u2018\u2019 ").rstrip(".!").strip()
    return msg.upper()


def parse_receive_event(raw):
    """Parse a Torn 'item received' event. Returns dict(sender_id, sender_name, item, qty, message) or None.

    Handles e.g. 'You were sent 4x Xanax from <a href=...XID=123>Name</a> with the message: OD STACK'
    and 'Name sent 4x Xanax to you with the message: OD STACK' (also 'Name sent you 4x Xanax ...', t236u).
    t236u: 'some' counts as 1 (Torn shows 'some' for a single item), so qty is never None for a parsed event.
    t236u: escaped link markup (&lt;a href=...XID=123&gt;Name&lt;/a&gt;) is unescaped first, so the sender name is clean.
    """
    if not raw:
        return None
    raw = str(raw)
    if "&lt;" in raw.lower():
        raw = html.unescape(raw)
    xid = re.search(r"XID=(\d+)", raw)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw))).strip()
    m = _RX_YOU_WERE_SENT.match(text) or _RX_SENT_TO_YOU.match(text) or _RX_SENT_YOU.match(text)
    if not m:
        return None
    q = m.group("qty").lower().replace(",", "").replace(" ", "")
    qty = int(q[:-1]) if q.endswith("x") else 1   # 'a', 'an', 'one', 'some' = 1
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
    if not _RX_OD_START.search(text):
        b = _parse_b_overdoses(text)   # t276u: wording (b) "You took some Xanax ... You overdosed."
        if b:
            return b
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
        # t269u: Events entries can name where the drug came from, e.g. "some Xanax from The $yndicate's armory"
        rest = re.sub(r"\s+from\s+\S.*$", "", rest, flags=re.I)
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


def _parse_b_overdoses(text):
    """t276u: parse wording (b) overdoses ("You took some Xanax and downed a glass of water. A headache was followed by
    nausea and vomiting. You overdosed." / "You popped the ecstasy pill into your mouth ... You overdosed.").
    Same dict shape as parse_overdose_events; drug from the taking sentence (None if no known drug is named)."""
    out = []
    ends = list(_RX_LOG_OD.finditer(text))
    prev_end = 0
    for m in ends:
        seg_start = prev_end
        prev_end = m.end()
        seg = text[seg_start:m.end()]
        tm = None
        for tm in _RX_TCT.finditer(seg):
            pass
        body_start = seg_start + (tm.end() if tm else 0)
        body = text[body_start:m.end()].strip()
        d = _b_drug(body)
        if not d:
            continue
        od_time = parse_tct_timestamp(text[seg_start + tm.start():seg_start + tm.end()]) if tm else None
        out.append({"od_time": od_time, "drug": d[0], "item": d[1], "qty": None, "hospital_seconds": None,
                    "energy": None, "nerve": None, "happiness": None, "raw": body[:300], "wording": "b"})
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


def _dose_cap_phrase(policy):
    """'N-dose cap', or for a Happy Jump row with both caps '4 Xanax / 1 Ecstasy dose cap'."""
    ecap = int(_policy_field(policy, "ecstasy_dose_cap", 0) or 0)
    if ecap > 0:
        return f"{int(_policy_field(policy, 'dose_cap', 0) or 0)} Xanax / {ecap} Ecstasy dose cap"
    return f"{_policy_field(policy, 'dose_cap')}-dose cap"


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
        if _policy_field(policy, "end_reason") == "manual_end" and t > policy["end_time"]:
            return False, (f"This overdose was at {format_tct(t)} TCT, after coverage on this policy was ended manually "
                           f"(coverage ended at {format_tct(policy['end_time'])} TCT), so it is not covered.")
        if _policy_field(policy, "end_reason") == "dose_cap" and t > policy["end_time"]:
            return False, (f"This overdose was at {format_tct(t)} TCT, after this policy's "
                           f"{_dose_cap_phrase(policy)} was reached (coverage ended at "
                           f"{format_tct(policy['end_time'])} TCT), so it is not covered.")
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


def find_claim_on_other_policy(conn, policy, parsed):
    """A claim for the same overdose already filed against ANOTHER policy of the same player (so one overdose
    is never paid twice when several policies overlap, e.g. several Weekly Premium policies)."""
    t = parsed.get("od_time") if parsed else None
    if not t:
        return None
    rows = conn.execute("""SELECT * FROM claims WHERE player_id = ? AND policy_id != ? AND status != 'rejected'
                           AND (od_time IS NOT NULL OR window_start IS NOT NULL) ORDER BY id""",
                        (policy["player_id"], policy["id"])).fetchall()
    for r in rows:
        lo, hi = r["window_start"], r["od_time"]
        if hi and abs(hi - t) <= CLAIM_CLOCK_SLACK:
            return r
        if lo is not None and hi is not None and lo - CLAIM_CLOCK_SLACK <= t <= hi + CLAIM_CLOCK_SLACK:
            return r
    return None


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
    if not ptype and p["message"] in RETIRED_MESSAGES:
        return (f"retired policy message ({p['message']}): {RETIRED_MESSAGES[p['message']]} is no longer sold, "
                f"refund the Xanax{hint}")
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


def payment_auto_create(conn, eid, p, ptype, ts, raw, now, activated):
    """t345u (simple mode): a Xanax payment with a current policy message (e.g. OD WEEK) and an amount that is one of that
    policy's current prices creates the policy for the sender and activates it at the payment time, exactly like a
    registered purchase paid at that moment. The message names the policy type and the amount picks the coverage level,
    so nothing is guessed. Anything else stays an unmatched payment for owner review, as before: no sender ID, a sender
    with a pending or unpaid registration, an amount that is not a price of that policy, or a policy rule that blocks it
    (check_rules). Overdose X is not detected (no player key): Standard payouts, the owner can approve a claim with
    odx=on. Returns True when a policy was created and activated."""
    if not p.get("sender_id") or not ptype or ptype not in POLICIES or POLICIES[ptype].get("retired"):
        return False
    prices = [pr for _, pr in premium_options(POLICIES[ptype])]
    if p.get("qty") not in prices:
        return False
    pid = int(p["sender_id"])
    if conn.execute("SELECT 1 FROM policies WHERE player_id = ? AND status IN ('pending', 'unpaid') AND paid_at IS NULL LIMIT 1",
                    (pid,)).fetchone():
        return False   # the sender registered on the site: owner review as before
    if check_rules(conn, pid, ptype, now):
        return False
    cfg = POLICIES[ptype]
    premium = int(p["qty"])
    name = (p.get("sender_name") or "").strip()[:60] or f"Player {pid}"
    cur = conn.execute(
        """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
                                 max_claims, has_overdose_x, status, duration_hours, test_mode, faction_id, faction_name,
                                 odx_detected_at, loyalty_disabled, dose_cap, ecstasy_dose_cap, multiplier, tier_ladder, payout_version,
                                 odx_declared, odx_source)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'pending', ?, 0, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, 0, 'none')""",
        (pid, name, ptype, cfg["message"], premium, premium, ts, cfg["max_claims"], cfg["hours"],
         int(not cfg.get("loyalty", True)), int(cfg.get("dose_cap", 0)), int(cfg.get("ecstasy_dose_cap", 0)), _registered_multiplier(ptype, premium),
         STACKCAT_LADDER_CURRENT if ptype in PAYOUT_TIERS else None, PAYOUT_VERSION_CURRENT.get(ptype)))
    row = conn.execute("SELECT * FROM policies WHERE id = ?", (cur.lastrowid,)).fetchone()
    ok, _ = activate(conn, row, ts, now)
    conn.execute("INSERT INTO processed_events (event_id, policy_id, event_time, event_text, processed_at) VALUES (?, ?, ?, ?, ?)",
                 (eid, row["id"], ts, raw[:1000], now))
    if ok:
        activated.append(row["id"])
        log.info("Payment created policy %s (%s, %s Xanax) for player %s (event %s)", row["id"], ptype, premium, pid, eid)
    return True


def process_events(conn, events, now):
    """Match received-Xanax events to pending policies; record the rest as unmatched payments.
    Returns list of activated policy ids."""
    activated = []
    done = {r[0] for r in conn.execute("SELECT event_id FROM processed_events")}
    done |= {r[0] for r in conn.execute("SELECT event_id FROM unmatched_payments")}
    since = int(get_setting(conn, "unmatched_since", "0") or 0)
    simple = bool(daily_setting(conn, "simple_mode"))   # t345u: payments create their policy in simple mode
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
            if ts > now - EVENT_SLACK and not simple:
                continue  # the player may still register in the next few minutes (t377u: no wait in simple mode)
            if ts >= since and simple and payment_auto_create(conn, eid, p, ptype, ts, raw, now, activated):
                done.add(eid)
                continue
            if ts > now - EVENT_SLACK:
                continue  # simple mode: not auto-created (e.g. wrong amount): keep the grace period before unmatched
        if ts < since:
            continue
        reason = explain_unmatched(conn, p, ptype, ts)
        conn.execute("""INSERT OR IGNORE INTO unmatched_payments (event_id, sender_id, sender_name, item, qty, message,
                                event_time, raw_text, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (eid, p["sender_id"], p["sender_name"], p["item"], p["qty"], p["message"], ts, raw[:2000],
                      reason, now))
        done.add(eid)
        log.info("Unmatched payment recorded (event %s): %s", eid, reason)
        if conn.execute("SELECT changes()").fetchone()[0]:
            notify_unmatched(conn, eid)   # t290u: new row only; sent after commit
    return activated


_RECHECK_ACTIVATED = []   # t245u: policies activated by the startup re-check, waiting for their baseline snapshot


def recheck_unmatched_payments(conn, now):
    """t236u: open unmatched payments are never re-read by process_events (their event id is already recorded), so on
    startup re-parse each open row's stored event text with the current parser. A row whose quantity, sender or message
    was misread before (e.g. 'some Xanax' stored as unknown quantity, escaped link markup in the sender name) is updated,
    and if it now matches a pending/unpaid policy exactly like a fresh payment would, that policy is activated and the
    row is closed as 'credited' (note says which policy). Rates, payouts and already resolved rows are not touched.
    Returns the list of activated policy ids."""
    activated = []
    rows = conn.execute("SELECT * FROM unmatched_payments WHERE status = 'open' ORDER BY event_time, id").fetchall()
    for u in rows:
        p = parse_receive_event(u["raw_text"] or "")
        if not p:
            continue
        if (p["qty"], p["sender_name"], p["sender_id"] if p["sender_id"] else u["sender_id"], p["message"], p["item"]) == \
                (u["qty"], u["sender_name"], u["sender_id"], u["message"], u["item"]):
            continue
        sid = p["sender_id"] if p["sender_id"] else u["sender_id"]
        p = dict(p, sender_id=sid)
        ts = int(u["event_time"] or 0)
        is_xanax = p["item"].lower() == "xanax"
        ptype = MESSAGE_TO_TYPE.get(p["message"]) if p["message"] else None
        matched = None
        if is_xanax and p["qty"] and ptype:
            who, arg = _sender_clause(p)
            matched = conn.execute(
                f"""SELECT * FROM policies WHERE status IN ('pending', 'unpaid') AND policy_type = ? AND premium = ?
                    AND created_at <= ? AND created_at >= ? AND {who} ORDER BY id LIMIT 1""",
                (ptype, p["qty"], ts + EVENT_SLACK, ts - PENDING_TTL, arg)).fetchone()
        if matched is not None:
            ok, _ = activate(conn, matched, ts, now)
            conn.execute("INSERT OR IGNORE INTO processed_events (event_id, policy_id, event_time, event_text, processed_at) "
                         "VALUES (?, ?, ?, ?, ?)", (u["event_id"], matched["id"], ts, (u["raw_text"] or "")[:1000], now))
            conn.execute("UPDATE unmatched_payments SET qty = ?, sender_id = ?, sender_name = ?, item = ?, message = ?, "
                         "status = 'credited', policy_id = ?, resolved_at = ?, resolved_via = 'auto re-check', note = ? WHERE id = ?",
                         (p["qty"], sid, p["sender_name"], p["item"], p["message"], matched["id"], now,
                          f"Credited to policy #{matched['id']} (matched on re-check)"
                          + ("" if ok else " - rejected by the rules, see refunds"), u["id"]))
            if ok:
                activated.append(matched["id"])
                _RECHECK_ACTIVATED.append(matched["id"])   # t245u: the poller takes the activation baseline snapshot
            log.info("Unmatched payment %s re-checked: matched policy %s", u["id"], matched["id"])
            continue
        reason = explain_unmatched(conn, p, ptype, ts)
        conn.execute("UPDATE unmatched_payments SET qty = ?, sender_id = ?, sender_name = ?, item = ?, message = ?, "
                     "reason = ? WHERE id = ?",
                     (p["qty"], sid, p["sender_name"], p["item"], p["message"], reason, u["id"]))
        log.info("Unmatched payment %s re-checked: %s", u["id"], reason)
    return activated


ECSTASY_RECOVERY_KEY = "migration_ecstasy_misspelled_payments_v1"


def recover_misspelled_ecstasy_payments(conn, now):
    """One-time startup recovery of open unmatched payments whose only problem was a misspelled Ecstasy message.
    Resolved payments and already processed events are never credited again. Ambiguous payments stay open for the owner.
    Like an owner credit from the unmatched queue, recovered coverage starts now (not back-dated to the payment)."""
    activated = []
    if get_setting(conn, ECSTASY_RECOVERY_KEY):
        return activated
    simple = bool(daily_setting(conn, "simple_mode"))
    since = int(get_setting(conn, "unmatched_since", "0") or 0)
    rows = conn.execute("SELECT * FROM unmatched_payments WHERE status = 'open' ORDER BY event_time, id").fetchall()
    for u in rows:
        u = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (u["id"],)).fetchone()
        if u is None or u["status"] != "open" or u["policy_id"] is not None:
            continue
        msg = normalize_message(u["message"])
        if msg not in ECSTASY_MISSPELLED_MESSAGES:
            continue
        eid = str(u["event_id"])
        if conn.execute("SELECT 1 FROM processed_events WHERE event_id = ?", (eid,)).fetchone():
            continue
        ts = int(u["event_time"] or 0)
        if (u["item"] or "").lower() != "xanax" or not u["qty"] or ts < since or ts <= 0:
            continue
        if u["raw_text"]:
            parsed = parse_receive_event(u["raw_text"])
            if not parsed or parsed["message"] != msg or parsed["qty"] != u["qty"] \
                    or parsed["item"].lower() != "xanax" \
                    or (parsed["sender_id"] and parsed["sender_id"] != u["sender_id"]):
                continue
        p = {"sender_id": u["sender_id"], "sender_name": u["sender_name"] or ""}
        who, arg = _sender_clause(p)
        # Do not replace another Ecstasy policy or credit a payment the owner may already have handled by confirming a policy.
        prior = conn.execute(
            f"""SELECT * FROM policies WHERE {who} AND policy_type IN ('ecstasy', 'fulljump') AND paid_at IS NOT NULL""",
            (arg,)).fetchall()
        if any(r["paid_at"] >= ts or (r["policy_type"] == "ecstasy" and r["status"] == "active" and r["end_time"] > now)
               for r in prior):
            continue
        matched = conn.execute(
            f"""SELECT * FROM policies WHERE status IN ('pending', 'unpaid') AND paid_at IS NULL AND test_mode = 0
                AND policy_type = 'ecstasy' AND premium = ? AND created_at <= ? AND created_at >= ? AND {who}
                ORDER BY id LIMIT 1""",
            (u["qty"], ts + EVENT_SLACK, ts - PENDING_TTL, arg)).fetchone()
        if matched is not None:
            if check_rules(conn, matched["player_id"], "ecstasy", now, exclude_id=matched["id"]):
                continue
            res = credit_unmatched(conn, u["id"], now, policy_id=matched["id"], via="auto re-check")
        else:
            if not simple or not u["sender_id"]:
                continue
            if u["qty"] not in [pr for _, pr in premium_options(POLICIES["ecstasy"])]:
                continue
            if conn.execute("SELECT 1 FROM policies WHERE player_id = ? AND status IN ('pending', 'unpaid') "
                            "AND paid_at IS NULL LIMIT 1", (u["sender_id"],)).fetchone():
                continue
            if check_rules(conn, u["sender_id"], "ecstasy", now):
                continue
            res = credit_unmatched(conn, u["id"], now, create=True, confirm=True, via="auto re-check")
        if res["ok"]:
            pid = res["policy_id"]
            conn.execute("INSERT INTO processed_events (event_id, policy_id, event_time, event_text, processed_at) "
                         "VALUES (?, ?, ?, ?, ?)", (eid, pid, ts, (u["raw_text"] or "")[:1000], now))
            activated.append(pid)
            _RECHECK_ACTIVATED.append(pid)
            log.info("Misspelled Ecstasy payment %s credited to policy %s", u["id"], pid)
    _set_setting(conn, ECSTASY_RECOVERY_KEY, str(now))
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
    rows = conn.execute("""SELECT id FROM policies WHERE player_id = ? AND status IN ('active', 'expired')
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
            "covered_drugs": covered, "tier": None}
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
        tiers = PAYOUT_TIERS.get(policy["policy_type"])
        if tiers and drug in covered and 1 <= info["drug_delta"] <= len(tiers):
            info["tier"] = info["drug_delta"]  # delta N = the Nth Xanax since activation caused the OD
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
    tiers = PAYOUT_TIERS.get(policy["policy_type"])
    if tiers and info["drug_delta"] > len(tiers):
        info["verdict"] = "unconfirmed"
        info["reason"] = (f"Xanax taken counter rose by {info['drug_delta']} since activation "
                          f"(Xanax {baseline.get(drug)}→{current.get(drug)}), more than the {len(tiers)} tiers "
                          f"this policy pays; owner decides the tier or payout")
        return info["verdict"], info
    if tiers and baseline.get("source") != "activation":
        info["verdict"] = "unconfirmed"
        info["reason"] = (f"tier baseline was not taken at activation (source: {baseline.get('source')}), so the "
                          f"Xanax count since coverage started is uncertain (Xanax {baseline.get(drug)}→{current.get(drug)})")
        return info["verdict"], info
    cap = int(_policy_field(policy, "dose_cap", 0) or 0)
    if cap > 0 and drug == "xanax":
        info["dose_cap"] = cap
        if info["drug_delta"] > cap:
            info["verdict"] = "unconfirmed"
            prev_used = _policy_field(policy, "doses_used")
            info["reason"] = (f"dose cap: the Xanax taken counter rose by {info['drug_delta']} since activation "
                              f"(Xanax {baseline.get(drug)}→{current.get(drug)}), past the {cap}-dose cap"
                              + (f" (last recorded before this check: {prev_used} of {cap})" if prev_used is not None else "")
                              + f". An overdose on dose {cap} or earlier is covered; one after the cap is not. "
                              "The counters cannot show which dose this overdose was, so the owner must review it")
            return info["verdict"], info
    ecstasy_cap = int(_policy_field(policy, "ecstasy_dose_cap", 0) or 0)
    if ecstasy_cap > 0 and drug == "ecstasy":
        info["ecstasy_dose_cap"] = ecstasy_cap
        if info["drug_delta"] > ecstasy_cap:
            info["verdict"] = "unconfirmed"
            prev_eused = _policy_field(policy, "ecstasy_doses_used")
            info["reason"] = (f"Ecstasy dose cap: the Ecstasy taken counter rose by {info['drug_delta']} since activation "
                              f"(Ecstasy {baseline.get(drug)}→{current.get(drug)}), past the {ecstasy_cap}-dose Ecstasy cap"
                              + (f" (last recorded before this check: {prev_eused} of {ecstasy_cap})" if prev_eused is not None else "")
                              + f". An overdose on Ecstasy dose {ecstasy_cap} or earlier is covered; one after the cap is not. "
                              "The counters cannot show which dose this overdose was, so the owner must review it")
            return info["verdict"], info
    max_doses = None if cap > 0 else POLICIES.get(policy["policy_type"], {}).get("max_doses")
    if max_doses and drug == "xanax" and info["drug_delta"] > max_doses:
        info["verdict"] = "unconfirmed"
        limit = "1 Xanax dose only" if max_doses == 1 else f"up to {max_doses} Xanax doses"
        info["reason"] = (f"this policy covers {limit}, but the Xanax taken counter rose by "
                          f"{info['drug_delta']} since purchase (Xanax {baseline.get(drug)}→{current.get(drug)})")
        return info["verdict"], info
    info["verdict"] = "confirmed"
    name = DRUG_DISPLAY.get(drug, drug)
    info["reason"] = (f"confirmed: overdoses {baseline['overdoses']}→{current['overdoses']} "
                      f"(delta {od_delta}, {prior} prior claim(s)); {name} taken "
                      f"{baseline.get(drug)}→{current.get(drug)}"
                      + (f"; {tier_label(info['tier'])}" if tiers and info.get("tier") else ""))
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
        rows = conn.execute(f"SELECT id, player_id FROM policies WHERE status IN ('active', 'expired') AND id IN ({','.join('?' * len(ids))})",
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
        """SELECT * FROM claims WHERE policy_id = ? AND source IN ('manual', 'forward') AND od_count IS NULL
           AND status IN ('needs_review', 'pending') ORDER BY id LIMIT 1""", (policy["id"],)).fetchone()
    text = f"Automatic: overdose #{od_count} detected between {t0} and {t1} (unix time)"
    exclude = manual["id"] if manual else None
    verdict, info = verify_claim_counters(conn, policy, drug, now, stats=stats, exclude_claim_id=exclude)
    if policy["policy_type"] in PAYOUT_TIERS:
        payout, breakdown = calc_payout(conn, policy, drug or "xanax", now, tier=info.get("tier"))
    status, note = _apply_verification(status, note, verdict, info)
    fac, ferr = read_player_faction(policy["player_id"], now)
    status, note, breakdown = apply_odx_check(status, note, breakdown, policy, faction=fac, fetch_error=ferr)
    vjson = json.dumps(info)
    if manual:  # the player already filed this overdose by hand: verify that claim instead of adding one
        merged = "forward+auto" if manual["source"] == "forward" else "manual+auto"
        conn.execute("""UPDATE claims SET source = ?, status = ?, drug = ?, od_count = ?, window_start = ?,
                               od_time = ?, payout = ?, payout_json = ?, note = ?, manual_ack = 1,
                               verify_verdict = ?, verify_json = ? WHERE id = ?""",
                     (merged, status, drug, od_count, t0, t1, payout, json.dumps(breakdown), note, verdict, vjson, manual["id"]))
        stamp_claim(conn, manual["id"])
        return manual["id"]
    cur = conn.execute(
        """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, drug, od_count,
                               window_start, od_time, payout, payout_json, note, verify_verdict, verify_json)
           VALUES (?, ?, ?, ?, ?, 'auto', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (policy["id"], policy["player_id"], text, status, now, drug, od_count, t0, t1, payout,
         json.dumps(breakdown), note, verdict, vjson))
    conn.execute("UPDATE policies SET claims_used = claims_used + 1 WHERE id = ?", (policy["id"],))
    stamp_claim(conn, cur.lastrowid)
    notify_claim(conn, cur.lastrowid)   # t290u: sent after commit
    return cur.lastrowid


def _manual_claim_for_window(conn, player_id, policy_ids, t0, t1):
    """An open or paid manual claim (not yet linked to a detected overdose) on one of `policy_ids` whose pasted overdose time
    falls in this detection window (±CLAIM_CLOCK_SLACK), or that has no time. Oldest first; None if there is none."""
    if not policy_ids:
        return None
    return conn.execute(
        f"""SELECT * FROM claims WHERE player_id = ? AND policy_id IN ({','.join('?' * len(policy_ids))})
            AND source IN ('manual', 'forward') AND od_count IS NULL AND status IN ('pending', 'needs_review', 'paid')
            AND (od_time IS NULL OR (od_time >= ? AND od_time <= ?)) ORDER BY id LIMIT 1""",
        (player_id, *policy_ids, t0 - CLAIM_CLOCK_SLACK, t1 + CLAIM_CLOCK_SLACK)).fetchone()


def classify_overdose(conn, player_id, od_count, drug, candidates, t0, t1, now, stats=None):
    """Decide what one overdose (counter value od_count, happened in (t0, t1]) means.
    Returns (outcome, claim_id, policy_id, note)."""
    if od_count is not None:
        dup = conn.execute("""SELECT * FROM claims WHERE player_id = ? AND od_count = ? AND status != 'rejected'
                              ORDER BY id LIMIT 1""", (player_id, od_count)).fetchone()
        if dup is not None:  # one claim per overdose (also enforced by ux_claims_player_od)
            return ("duplicate", dup["id"], dup["policy_id"],
                    f"Overdose #{od_count} already has claim #{dup['id']}; one overdose is only paid once.")
    pols = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND status IN ('active', 'expired') AND paid_at IS NOT NULL
                           AND end_time > 0 AND paid_at < ? AND end_time > ? ORDER BY end_time, id""",
                        (player_id, t1, t0)).fetchall()
    if not pols:
        capped = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND status IN ('active', 'expired') AND end_reason = 'dose_cap'
                                 AND end_time <= ? AND end_time > ? ORDER BY end_time DESC, id DESC LIMIT 1""",
                              (player_id, t1, t0 - 30 * 86400)).fetchone()
        if capped is None:
            ended = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND status IN ('active', 'expired') AND end_reason = 'manual_end'
                                    AND end_time <= ? AND end_time > ? ORDER BY end_time DESC, id DESC LIMIT 1""",
                                 (player_id, t1, t0 - 30 * 86400)).fetchone()
            if ended and (drug is None or drug in POLICY_DRUGS[ended["policy_type"]]):
                return ("not_covered", None, ended["id"],
                        f"Not covered: {_policy_label(ended)} coverage was ended manually at {format_tct(ended['end_time'])} TCT; "
                        f"this overdose happened after that.")
        if capped and (drug is None or drug in POLICY_DRUGS[capped["policy_type"]]):
            return ("not_covered", None, capped["id"],
                    f"Not covered: {_policy_label(capped)} ended at {format_tct(capped['end_time'])} TCT because its "
                    f"{_dose_cap_phrase(capped)} was reached; this overdose happened after the cap.")
        return "not_covered", None, None, "No policy was active at that time."
    full = [p for p in pols if p["paid_at"] <= t0 and p["end_time"] >= t1]
    partial = [p for p in pols if p not in full]
    # One payout per overdose: if the player already filed this overdose by hand on one of the overlapping policies, the
    # detection links to that claim (on that policy) instead of filing a second claim on another policy.
    manual = _manual_claim_for_window(conn, player_id, [p["id"] for p in pols], t0, t1)
    if manual is not None:
        mp = next(p for p in pols if p["id"] == manual["policy_id"])
        if manual["status"] == "paid":
            conn.execute("""UPDATE claims SET source = ?, od_count = ?, window_start = ?, manual_ack = 1
                            WHERE id = ?""", ("forward+auto" if manual["source"] == "forward" else "manual+auto",
                                              od_count, t0, manual["id"]))
            return ("claim_filed", manual["id"], mp["id"],
                    f"Already claimed by hand and paid (claim #{manual['id']} on {_policy_label(mp)}); not filed again.")
        st = "pending" if mp in full else "needs_review"
        cid = _file_claim(conn, mp, st, drug, od_count, t0, t1, now,
                          f"Overdose{' on ' + drug if drug else ''} during coverage (already filed by hand).", stats=stats)
        return ("claim_filed" if st == "pending" else "needs_review"), cid, mp["id"], f"Covered by {_policy_label(mp)} (linked to manual claim #{cid})."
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
    """Compare fresh counters with the last snapshot; file claims for new overdoses, then update the per-policy
    dose counts (overdoses in this window are classified before a dose cap can end coverage).
    Call inside a transaction. Returns a list of (od_count, outcome, claim_id)."""
    prev = conn.execute("SELECT * FROM od_trackers WHERE player_id = ?", (player_id,)).fetchone()
    results = _detect_overdoses(conn, player_id, stats, now, prev)
    update_dose_usage(conn, player_id, stats, now, prev)
    return results


def update_dose_usage(conn, player_id, stats, now, prev=None):
    """Live per-policy dose tracking for policies with a dose cap (30-Day Monthly Flex; Weekly / Catastrophic Stack rows sold since t127u;
    Happy Jump rows sold since t425u, which also have an Ecstasy cap).
    doses_used = current Xanax taken counter - the policy's baseline snapshot (never decreases, floored at 0).
    ecstasy_doses_used = the same for the Ecstasy taken counter, for rows with ecstasy_dose_cap > 0.
    When doses_used reaches the cap, coverage ends now: end_time = now, end_reason = 'dose_cap'.
    t425u: a row with both caps (Happy Jump: 4 Xanax / 1 Ecstasy) ends only once BOTH caps are reached, so the 4th Xanax
    alone does not end coverage while the Ecstasy dose is still unused.
    Returns a list of (policy_id, doses_used, cap_reached)."""
    x = stats.get("xanax") if stats else None
    e = stats.get("ecstasy") if stats else None
    if x is None and e is None:
        return []
    since = prev["checked_at"] if prev is not None else 0
    rows = conn.execute("""SELECT p.*, s.xanax AS base_xanax, s.ecstasy AS base_ecstasy FROM policies p JOIN policy_snapshots s ON s.policy_id = p.id
                           WHERE p.player_id = ? AND p.status IN ('active', 'expired') AND (p.dose_cap > 0 OR p.ecstasy_dose_cap > 0) AND p.end_time > 0
                             AND p.end_reason IS NULL AND p.end_time > ?""", (player_id, since)).fetchall()
    out = []
    for r in rows:
        cap = int(r["dose_cap"] or 0)
        ecap = int(_policy_field(r, "ecstasy_dose_cap", 0) or 0)
        used = int(r["doses_used"] or 0)
        eused = int(_policy_field(r, "ecstasy_doses_used") or 0)
        if cap > 0:
            if r["base_xanax"] is None or x is None:
                if ecap <= 0:
                    continue
            else:
                used = max(0, int(x) - int(r["base_xanax"]), used)
                conn.execute("UPDATE policies SET doses_used = ?, doses_checked_at = ? WHERE id = ?", (used, now, r["id"]))
        if ecap > 0 and r["base_ecstasy"] is not None and e is not None:
            eused = max(0, int(e) - int(r["base_ecstasy"]), eused)
            conn.execute("UPDATE policies SET ecstasy_doses_used = ?, doses_checked_at = ? WHERE id = ?", (eused, now, r["id"]))
        if ecap > 0:
            reached = (cap <= 0 or used >= cap) and eused >= ecap and status_of(r, now) == "active"
        else:
            if r["base_xanax"] is None or x is None:
                continue
            reached = used >= cap and status_of(r, now) == "active"
        if reached:
            conn.execute("""UPDATE policies SET end_time = ?, end_reason = 'dose_cap', cap_reached_at = ? WHERE id = ?""",
                         (min(r["end_time"], now), now, r["id"]))
            if ecap > 0:
                log.info("Policy %s: dose caps reached (%s of %s Xanax, %s of %s Ecstasy); coverage ended",
                         r["id"], used, cap, eused, ecap)
            else:
                log.info("Policy %s: dose cap reached (%s of %s Xanax doses); coverage ended", r["id"], used, cap)
        out.append((r["id"], used, reached))
    return out


def _detect_overdoses(conn, player_id, stats, now, prev):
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
           WHERE p.status IN ('active', 'expired') AND p.paid_at IS NOT NULL AND p.end_time > 0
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
            if not key:
                notify_poller(conn, "owner_key_missing", "No owner key is configured (TORN_OWNER_KEY or owner_key.txt).")
            if key:
                try:
                    events = fetch_owner_events(key)
                    notify_poller(conn, None)
                    with conn:
                        activated = process_events(conn, events, now)
                    try:
                        with conn:
                            process_forwarded_events(conn, events, now)   # t276u: forwarded overdose events -> claims
                    except Exception:
                        log.exception("Forwarded event check failed")
                except TornError as e:
                    log.warning("Payment check failed: %s", e)
                    etype = _poll_error_type(e)
                    _poll_health["hint"] = torn_key_hint(e)   # t319u
                    if etype != "torn_error" or _poll_health["torn_failures"] + 1 >= POLL_ERROR_REPEATS:
                        notify_poller(conn, etype, str(e))
                    else:
                        _poll_health["torn_failures"] += 1
            while _RECHECK_ACTIVATED:   # t245u: baseline snapshot for policies the startup re-check activated
                activated.append(_RECHECK_ACTIVATED.pop())
            with conn:
                expire_unpaid(conn, now)         # t204u: sunset pending registrations older than 24h
                expire_due_policies(conn, now)   # t202u: before the referral sweep and the overdose checks
            try:
                with conn:
                    referral_tick(conn, now)   # t172u: commission sweep every cycle, weekly payout job
            except Exception:
                log.exception("Referral sweep failed")
            sweep_hj_refunds_safely(now)   # t368u: queue Happy Jump refunds for policies whose coverage ended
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
        try:
            daily_tick()   # t337u: reserve reading/alert, daily backup, daily summary (only in the poller process)
        except Exception:
            log.exception("Daily jobs error")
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


# t139u: user-facing policy display names. Stored data (payout_json formulas of older claims) may contain the old
# names; they are renamed when sent to the owner UI, never migrated in the DB.
POLICY_DISPLAY_RENAMES = (
    ("Full Happy Jump Protection", "Happy Jump Protection"),
    ("Full Happy Jump", "Happy Jump Protection"),
    ("Catastrophic Stack Protection", "Energy Stack Protection"),
    ("Catastrophic Stack", "Energy Stack Protection"),
    ("30-Day Monthly Flex", "Monthly Protection"),
    ("Monthly Flex", "Monthly Protection"),
    ("Xanax 1 Dose", "Single Xanax"),
)


def rename_policy_display(text):
    """Replace old policy display names in a display string (policy names only; drug names are untouched)."""
    if not isinstance(text, str):
        return text
    for old, new in POLICY_DISPLAY_RENAMES:
        text = text.replace(old, new)
    return text


def claim_dict(r):
    bd = json.loads(r["payout_json"]) if r["payout_json"] else None
    if isinstance(bd, dict) and isinstance(bd.get("formula"), str):
        bd = dict(bd, formula=rename_policy_display(bd["formula"]))
    out = {
        "id": r["id"], "status": r["status"], "status_label": CLAIM_STATUS_LABELS.get(r["status"], r["status"]),
        "source": r["source"], "player_id": r["player_id"], "player_name": r["player_name"],
        "profile_url": _profile(r["player_id"]), "policy_id": r["policy_id"], "policy_type": r["policy_type"],
        "premium": r["premium"], "has_overdose_x": bool(r["has_overdose_x"]), "drug": r["drug"],
        "odx_source": policy_odx_source(r), "odx_declared": bool(_policy_field(r, "odx_declared", 0)),
        "od_count": r["od_count"], "od_window_start": r["window_start"], "od_time": r["od_time"] or r["created_at"],
        "payout": r["payout"], "payout_breakdown": bd,
        "xanax_price_usd": r["xanax_price_usd"], "usd_value": r["usd_value"], "price_source": r["price_source"],
        "price_recorded_at": r["price_recorded_at"],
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


_CLAIM_SELECT = """SELECT c.*, p.player_name, p.policy_type, p.premium, p.has_overdose_x, p.odx_source, p.odx_declared
                   FROM claims c JOIN policies p ON p.id = c.policy_id"""


def list_claims(conn, which="open", limit=200):
    where = "c.status IN ('pending', 'needs_review')" if which == "open" else "1=1"
    rows = conn.execute(f"{_CLAIM_SELECT} WHERE {where} ORDER BY CASE c.status WHEN 'needs_review' THEN 0 "
                        f"WHEN 'pending' THEN 1 ELSE 2 END, c.id DESC LIMIT ?", (limit,)).fetchall()
    return mark_monitored(conn, [claim_dict(r) for r in rows])   # OIB-140


def list_unmatched(conn, which="open", limit=200):
    where = "status = 'open'" if which == "open" else ("status != 'open'" if which == "closed" else "1=1")   # t247u: closed
    rows = conn.execute(f"SELECT * FROM unmatched_payments WHERE {where} ORDER BY event_time DESC LIMIT ?",
                        (limit,)).fetchall()
    return [{**dict(r), "profile_url": _profile(r["sender_id"]) if r["sender_id"] else None} for r in rows]


def list_refunds(conn):
    rows = conn.execute("""SELECT * FROM policies WHERE status = 'rejected' AND refund_status IS NULL
                           ORDER BY id DESC""").fetchall()
    return [{"policy_id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
             "profile_url": _profile(r["player_id"]), "policy_type": r["policy_type"], "premium": r["premium"],
             "message": r["message"], "paid_at": r["paid_at"], "reason": rename_policy_display(r["note"])} for r in rows]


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


# t415u/t416u: Owner Dashboard "Expected losses" (At a glance). Torn's base overdose chance per dose WITHOUT Overdose X
# perks or the faction reduction, as the user specified: 2.5% per Xanax dose, 3.5% per Ecstasy dose. Retired drugs
# (Vicodin, LSD) fall back to the Xanax rate.
BASE_OD_RISK_XANAX = 0.025
BASE_OD_RISK_ECSTASY = 0.035
BASE_OD_RISK_FALLBACK = BASE_OD_RISK_XANAX
# Doses a policy covers when it has neither a dose cap nor max_doses (retired types), by coverage length.
POTENTIAL_LOSS_DEFAULT_DOSES = {"stack48": 4, "weekly": 21}


def _od_risk(drug):
    return {"xanax": BASE_OD_RISK_XANAX, "ecstasy": BASE_OD_RISK_ECSTASY}.get(drug, BASE_OD_RISK_FALLBACK)


def _std_payout(conn, r, now, drug, tier=None):
    """Payout (Xanax) the row would pay for one claim on its own stored terms, valued at the STANDARD (non-ODX) amount:
    multiplier, payout version / tier ladder, loyalty bonus. Overdose X at purchase is ignored on purpose."""
    try:
        return int(calc_payout(conn, r, drug, now, odx=False, tier=tier)[0])
    except (TypeError, ValueError):
        # Unreadable stored payout version: value the row with the current terms instead of failing the dashboard.
        d = dict(r)
        d["payout_version"] = PAYOUT_VERSION_CURRENT.get(r["policy_type"], 1)
        return int(calc_payout(conn, d, drug, now, odx=False, tier=tier)[0])


def policy_expected_loss(conn, r, now):
    """Expected Xanax loss of one policy in force, using the base (no-ODX) overdose chances.

    Doses:
    - xanax1 / ecstasy / vicodin / lsd: one dose -> p * payout.
    - stackcat: the 4-dose tiered ladder. Doses already taken (doses_used, when tracked) are skipped; the next dose is
      tier doses_used + 1. Sum over the remaining tiers k of (1 - p)^(j) * p * L_k, j = doses since the next one.
    - fulljump: 4 Xanax + 1 Ecstasy, 1 claim:
      (1 - (1 - p_x)^4) * xanax_payout + (1 - p_x)^4 * p_e * ecstasy_payout.
    - multi-dose policies (weekprot, weekess, monthly, retired weeklies / stack48): N = dose cap (or max_doses).
      Remaining doses N_rem = doses left under the cap when doses are tracked, otherwise N scaled by the share of the
      coverage period still to run, (1 - policy_earned_fraction). With 1 claim left, expected loss =
      (1 - (1 - p)^N_rem) * payout; with more claims left, min(claims_left, N_rem * p) * payout.
    """
    ptype = r["policy_type"]
    cfg = POLICIES.get(ptype, {})
    claims_left = max(0, int(r["max_claims"] or 0) - int(r["claims_used"] or 0))
    if claims_left <= 0:
        return 0.0
    px, pe = BASE_OD_RISK_XANAX, BASE_OD_RISK_ECSTASY
    if ptype == "stackcat":
        ladder = tier_ladder_for(r)
        cap, used, _left = dose_info(r)
        start = int(used or 0)
        total = 0.0
        for j, k in enumerate(range(start + 1, len(ladder) + 1)):
            total += ((1 - px) ** j) * px * _std_payout(conn, r, now, "xanax", tier=k)
        return total
    if ptype == "fulljump":
        no_x = (1 - px) ** 4
        return (1 - no_x) * _std_payout(conn, r, now, "xanax") + no_x * pe * _std_payout(conn, r, now, "ecstasy")
    drugs = POLICY_DRUGS.get(ptype, {"xanax"})
    drug = "ecstasy" if drugs == {"ecstasy"} else ("xanax" if "xanax" in drugs else sorted(drugs)[0])
    p = _od_risk(drug)
    payout = _std_payout(conn, r, now, drug)
    hours = int(_policy_field(r, "duration_hours") or cfg.get("hours") or 0)
    single = ptype in ("xanax1", "ecstasy", "vicodin", "lsd") or (hours <= 2 and not cfg.get("dose_cap"))
    if single:
        return p * payout
    cap, used, left = dose_info(r)
    n_full = cap or cfg.get("max_doses") or POTENTIAL_LOSS_DEFAULT_DOSES.get(ptype) or (21 if hours <= 168 else 85)
    if left is not None:
        n_rem = float(left)
    else:
        n_rem = max(0.0, (1.0 - policy_earned_fraction(r, now)) * float(n_full))
    if claims_left == 1:
        return (1 - (1 - p) ** n_rem) * payout
    return min(claims_left, n_rem * p) * payout


def potential_losses(conn, now):
    """Owner Dashboard At a glance: expected losses (Xanax) over policies currently in force, plus current Xanax inventory.
    In force = status active, paid, not a test purchase, not refunded, coverage not ended (end_time > now), claims left."""
    rows = conn.execute("""SELECT * FROM policies WHERE status = 'active' AND paid_at IS NOT NULL AND test_mode = 0
                           AND refund_status IS NULL AND end_time IS NOT NULL AND end_time > ? AND claims_used < max_claims
                           ORDER BY id""", (now,)).fetchall()
    total, by_type = 0.0, {}
    for r in rows:
        v = policy_expected_loss(conn, r, now)
        total += v
        by_type[r["policy_type"]] = round(by_type.get(r["policy_type"], 0.0) + v, 3)
    try:
        rs = reserve_status(conn, now)
    except Exception:
        rs = {"xanax": None, "source": None, "source_label": "not available"}
    return {"expected_xanax": round(total, 2), "active_policies": len(rows),
            "rates": {"xanax": BASE_OD_RISK_XANAX, "ecstasy": BASE_OD_RISK_ECSTASY},
            "by_type": by_type,
            "inventory_xanax": rs.get("xanax"), "inventory_source": rs.get("source"),
            "inventory_source_label": rs.get("source_label"),
            "basis": ("Expected claim payouts over policies in force (active, paid, non-test, claims left), using the base "
                      "overdose chance without Overdose X perks: 2.5% per Xanax dose, 3.5% per Ecstasy dose. Payouts use "
                      "each policy's stored terms at the standard (non-ODX) amount.")}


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
    seen = int(get_setting(conn, "unmatched_seen_id", "0") or 0)   # t247u: highest unmatched id the owner has acknowledged
    unm_new = one("SELECT COUNT(*) FROM unmatched_payments WHERE status = 'open' AND id > ?", seen)[0]
    recv_pol = one("SELECT COALESCE(SUM(premium), 0) FROM policies WHERE paid_at IS NOT NULL AND test_mode = 0")[0]
    recv_unm = one("SELECT COALESCE(SUM(qty), 0) FROM unmatched_payments WHERE (item = 'Xanax' OR LOWER(item) = 'xanax') "
                   "AND status != 'credited'")[0]   # t245u: a credited payment is counted once, as its policy's premium
    paid_claims = one("""SELECT COALESCE(SUM(c.payout), 0) FROM claims c JOIN policies p ON p.id = c.policy_id
                         WHERE p.test_mode = 0 AND c.status = 'paid'""")[0]
    paid_hj = one("""SELECT COALESCE(SUM(r.amount_xanax), 0) FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                     WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'""")[0]
    try:
        paid_rew = one("SELECT COALESCE(SUM(amount_xanax), 0) FROM referral_rewards WHERE status = 'paid'")[0]
    except sqlite3.Error:
        paid_rew = 0
    paid_out = paid_claims + paid_hj + paid_rew
    refunded = one("SELECT COALESCE(SUM(premium), 0) FROM policies WHERE refund_status = 'refunded'")[0] + \
        one("SELECT COALESCE(SUM(qty), 0) FROM unmatched_payments WHERE status = 'refunded'")[0]
    return {
        "pending_payments": pend[0], "pending_payments_xanax": pend[1], "active_policies": active,
        "claims_to_pay": to_pay[0], "claims_to_pay_xanax": to_pay[1], "claims_needing_review": review,
        "refunds_owed": refunds[0], "refunds_owed_xanax": refunds[1],
        "unmatched_open": unm[0], "unmatched_open_xanax": unm[1], "unmatched_new": unm_new, "unmatched_seen_id": seen,
        "xanax_owed": to_pay[1] + refunds[1],
        "potential_losses": potential_losses(conn, now),   # t415u: At a glance expected losses + Xanax inventory
        "xanax_received": recv_pol + recv_unm, "xanax_paid_out": paid_out, "xanax_refunded": refunded,
        "owner_key_configured": bool(load_owner_key()),
        "discord_notifications": bool(discord_webhook()[0]),   # t290u: on/off only, never the URL
        "discord_alerts": notify_state(),   # t295u: webhook configured + master switch, never the URL
        "ownerKeyCheck": owner_key_diagnostic()["text"],   # t319u: safe owner key diagnostic, never the key
        "last_payment_check": int(_last_poll) or None, "last_overdose_check": int(_last_od_poll) or None,
    }


def owner_stats(conn, now):
    """Owner-dashboard stats, derived from the policies and claims tables (no separate counters). Test purchases are
    excluded everywhere. "Sold" = a policy whose premium was received and activated (paid_at set, status active or
    replaced, not refunded); "registered" = every non-test policy row, paid or not. Claims are every non-test claim by
    status. Xanax paid = SUM(claims.payout) over paid claims; the $ figures only count claims with a recorded price."""
    one = lambda sql, *a: conn.execute(sql, a).fetchone()
    sold = one(f"SELECT COUNT(*) FROM policies p WHERE {SOLD_POLICY_SQL}")[0]
    registered = one("SELECT COUNT(*) FROM policies WHERE test_mode = 0")[0]
    by = {r["status"]: r["n"] for r in conn.execute(
        """SELECT c.status, COUNT(*) AS n FROM claims c JOIN policies p ON p.id = c.policy_id
           WHERE p.test_mode = 0 GROUP BY c.status""")}
    paid = one("""SELECT COUNT(*), COALESCE(SUM(c.payout), 0),
                         COALESCE(SUM(CASE WHEN c.xanax_price_usd IS NOT NULL THEN 1 ELSE 0 END), 0),
                         COALESCE(SUM(CASE WHEN c.xanax_price_usd IS NOT NULL THEN c.usd_value END), 0),
                         COALESCE(SUM(CASE WHEN c.xanax_price_usd IS NULL THEN 1 ELSE 0 END), 0),
                         COALESCE(SUM(CASE WHEN c.xanax_price_usd IS NULL THEN c.payout END), 0)
                  FROM claims c JOIN policies p ON p.id = c.policy_id
                  WHERE p.test_mode = 0 AND c.status = 'paid'""")
    # t436u/t437u/t438u/t457u: count every paid Xanax payout (paid claims, paid Happy Jump refunds,
    # and paid referral rewards) as a paid claim payment + Xanax $ cost in the tracker.
    ref_paid = one("""SELECT COUNT(*), COALESCE(SUM(r.amount_xanax), 0),
                             COALESCE(SUM(CASE WHEN r.xanax_price_usd IS NOT NULL THEN 1 ELSE 0 END), 0),
                             COALESCE(SUM(CASE WHEN r.xanax_price_usd IS NOT NULL THEN r.usd_value END), 0),
                             COALESCE(SUM(CASE WHEN r.xanax_price_usd IS NULL THEN 1 ELSE 0 END), 0),
                             COALESCE(SUM(CASE WHEN r.xanax_price_usd IS NULL THEN r.amount_xanax END), 0)
                      FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                      WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'""")
    try:
        rew_paid = one("""SELECT COUNT(*), COALESCE(SUM(amount_xanax), 0),
                                 COALESCE(SUM(CASE WHEN xanax_price_usd IS NOT NULL THEN 1 ELSE 0 END), 0),
                                 COALESCE(SUM(CASE WHEN xanax_price_usd IS NOT NULL THEN usd_value END), 0),
                                 COALESCE(SUM(CASE WHEN xanax_price_usd IS NULL THEN 1 ELSE 0 END), 0),
                                 COALESCE(SUM(CASE WHEN xanax_price_usd IS NULL THEN amount_xanax END), 0)
                          FROM referral_rewards
                          WHERE status = 'paid'""")
    except sqlite3.Error:
        rew_paid = (0, 0, 0, 0, 0, 0)
    return {
        "policies_sold": sold, "policies_registered": registered,
        "claims_total": sum(by.values()) + ref_paid[0] + rew_paid[0],
        "claims_paid": by.get("paid", 0) + ref_paid[0] + rew_paid[0],
        "claims_pending": by.get("pending", 0),
        "claims_needs_review": by.get("needs_review", 0), "claims_denied": by.get("rejected", 0),
        "xanax_paid_total": paid[1] + ref_paid[1] + rew_paid[1],
        "usd_paid_priced": paid[3] + ref_paid[3] + rew_paid[3],
        "paid_claims_priced": paid[2] + ref_paid[2] + rew_paid[2],
        "paid_claims_unpriced": paid[4] + ref_paid[4] + rew_paid[4],
        "xanax_paid_unpriced": paid[5] + ref_paid[5] + rew_paid[5],
        "refunds_paid_count": ref_paid[0], "refunds_paid_xanax": ref_paid[1],
        "referral_rewards_paid_count": rew_paid[0], "referral_rewards_paid_xanax": rew_paid[1],
        "generated_at": now,
    }


def dashboard(conn, now):
    hj = conn.execute("SELECT COUNT(*), COALESCE(SUM(amount_xanax), 0) FROM policy_refunds WHERE status = 'eligible'").fetchone()
    return {"summary": summary(conn, now), "stats": owner_stats(conn, now), "claims": list_claims(conn, "open"),
            "recent_claims": [c for c in list_claims(conn, "all", 30) if c["status"] in ("paid", "rejected")],
            "unmatched": list_unmatched(conn, "open"), "refunds": list_refunds(conn),
            "hj_refunds_eligible": int(hj[0] or 0), "hj_refunds_eligible_xanax": int(hj[1] or 0),   # t432u
            "forwards": list_forwarded(conn, "open"), "forwards_recent": list_forwarded(conn, "all", 30),   # t276u
            "pending_payments": list_pending_payments(conn, now), "overdoses": list_overdoses(conn, 30),
            "testimonials_pending": testimonials_pending_count(conn),   # OIB-128: reviews waiting for moderation
            "monitored_customers": list_monitored_customers(conn),   # OIB-140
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
    if str(flt.get("policy_status") or "").lower() == "all":   # t247u: ?status=all = every status, like which=all
        which, flt = "all", dict(flt, policy_status="")
    if which == "closed":                                     # t247u: refunded / ignored / credited only
        clauses.append("u.status != 'open'")
    elif which != "all" and not flt.get("claim_status") and not flt.get("policy_status"):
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
    if st == "active" and r["end_time"] and r["end_time"] <= (now if now is not None else int(time.time())):
        st = "expired"   # t202u: never show a lapsed policy as active, even before expire_due_policies has persisted it
    elif st == "pending" and r["paid_at"] is None and \
            (now if now is not None else int(time.time())) >= r["created_at"] + PENDING_TTL:
        st = "unpaid"    # t204u: never show a registration unpaid for 24h as pending, even before it is persisted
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
        "odx_source": policy_odx_source(r), "odx_declared": bool(_policy_field(r, "odx_declared", 0)),
        "test_mode": bool(_policy_field(r, "test_mode", 0)),
        "note": rename_policy_display(_policy_field(r, "note")), "refund_status": _policy_field(r, "refund_status"),
        "refunded_at": _policy_field(r, "refunded_at"),
        # OIB-154: stored multiplier and the owner-entered manual marker / note (policy_dict feeds owner views only).
        "multiplier": (int(_policy_field(r, "multiplier")) if _policy_field(r, "multiplier") is not None
                       else policy_multiplier(r["policy_type"], r["premium"])),
        "owner_manual": bool(_policy_field(r, "owner_manual", 0)),
        "manual_note": _policy_field(r, "manual_note"), "manual_entered_at": _policy_field(r, "manual_entered_at"),
        **_dose_fields(r, now if now is not None else int(time.time())),
        **_happy_jump_dose_display(r),
    }


def _happy_jump_dose_display(r):
    """OIB-142: Owner Dashboard Policies list only. Happy Jump covers 4 Xanax + 1 Ecstasy, so the owner Doses column
    shows both drugs. Rows registered before the back-end caps (dose_cap / ecstasy_dose_cap 0) fall back to the Happy
    Jump policy config. Customer endpoints do not use policy_dict, so Happy Jump caps stay hidden from customers."""
    if r["policy_type"] != "fulljump":
        return {}
    cfg = POLICIES["fulljump"]
    xcap = int(_policy_field(r, "dose_cap", 0) or 0) or int(cfg.get("dose_cap", 4))
    ecap = int(_policy_field(r, "ecstasy_dose_cap", 0) or 0) or int(cfg.get("ecstasy_dose_cap", 1))
    xused = _policy_field(r, "doses_used")
    eused = _policy_field(r, "ecstasy_doses_used")
    return {"hj_xanax_cap": xcap, "hj_xanax_used": None if xused is None else int(xused),
            "hj_ecstasy_cap": ecap, "hj_ecstasy_used": None if eused is None else int(eused)}


def _dose_fields(r, now):
    cap, used, left = dose_info(r)
    reason = end_reason_of(r, now)
    return {"dose_cap": cap, "doses_used": used, "doses_remaining": left,
            "doses_checked_at": _policy_field(r, "doses_checked_at"),
            "end_reason": reason, "end_reason_label": END_REASON_LABELS.get(reason) if reason else None,
            "manual_end_reason": _policy_field(r, "manual_end_reason") if reason == "manual_end" else None}


def _customer_status_label(r, st, now):
    label = status_label_of(r, st, now)
    if r["policy_type"] == "fulljump" and label == "Ended (dose cap reached)":
        return STATUS_LABELS.get("expired", "Expired")
    if label == "Ended manually":   # t428u: customers see a normal expiry
        return STATUS_LABELS.get("expired", "Expired")
    return label


def _customer_dose_fields(r, now):
    """Dose fields for the customer's own policy history. t425u: Happy Jump dose caps are enforced back-end only, so
    they are not shown to customers (dose fields stay empty and a dose-cap ending reads as a normal expiry)."""
    d = _dose_fields(r, now)
    d.pop("manual_end_reason", None)   # t428u: the owner's reason is never shown to customers
    if d.get("end_reason") == "manual_end":   # t428u
        d["end_reason"] = "duration" if r["end_time"] and r["end_time"] <= now else None
        d["end_reason_label"] = END_REASON_LABELS.get(d["end_reason"]) if d["end_reason"] else None
    if r["policy_type"] == "fulljump":
        d.update(dose_cap=None, doses_used=None, doses_remaining=None, doses_checked_at=None)
        if d.get("end_reason") == "dose_cap":
            d["end_reason"] = "duration" if r["end_time"] and r["end_time"] <= now else None
            d["end_reason_label"] = END_REASON_LABELS.get(d["end_reason"]) if d["end_reason"] else None
    return d


def policy_expiration_at(r):
    """OIB-148: scheduled coverage expiration for the Owner Dashboard Policies list.

    Activation stores end_time = paid_at + the row's own duration_hours. A dose-cap or manual end later
    overwrites end_time with the moment coverage actually stopped, so for those rows the scheduled
    expiration is rebuilt from paid_at + duration_hours (the end-reason labels stay in the Status column).
    Policies that were never activated (pending, unpaid, or paid but rejected) have no expiration: None.
    """
    paid = r["paid_at"]
    end = int(r["end_time"] or 0)
    status = r["status"]
    if paid is None or (status in ("pending", "unpaid", "rejected") and end <= 0):
        return None
    if status not in ("active", "expired", "replaced", "claimed") and end <= 0:
        return None
    hours = _policy_field(r, "duration_hours") or (POLICIES.get(r["policy_type"]) or {}).get("hours") or 0
    scheduled = int(paid) + int(round(float(hours) * 3600)) if hours else None
    if _policy_field(r, "end_reason") in ("dose_cap", "manual_end"):
        return scheduled or (end or None)
    if end > 0:
        return end
    return scheduled


def query_policies(conn, now, flt, owner_list=False):
    params = []
    where = _policy_where(flt, params)
    count_params = None
    if not flt.get("policy_status"):   # t204u: sunset (unpaid) registrations only show under the "Unpaid" filter
        where += " AND p.status != 'unpaid' AND NOT (p.status = 'pending' AND p.paid_at IS NULL AND p.created_at <= ?)"
        params.append(now - PENDING_TTL)
    # t456u: the Owner Dashboard Policies list leaves out OompaX's own expired policies (matched by player id or name),
    # whether stored 'expired' or still stored 'active' after coverage ended. Only this list is filtered: the rows stay
    # in the database and reports, stats, revenue, claims and underwriting are unchanged. Applied before COUNT so the
    # total and paging match the rows shown.
    lapsed = "(p.status = 'active' AND p.end_time IS NOT NULL AND p.end_time > 0 AND p.end_time <= ?)"
    if owner_list:
        where += (f" AND NOT ((p.status = 'expired' OR {lapsed}) AND "
                  "(p.player_id = ? OR LOWER(TRIM(COALESCE(p.player_name, ''))) = 'oompax'))")
        count_params = params + [now, OWNER_ID]
    total = conn.execute(f"SELECT COUNT(*) FROM policies p WHERE {where}",
                         params if count_params is None else count_params).fetchone()[0]
    limit, offset = _page(flt)
    # t453u: owner Policies list: active policies first, then other non-expired policies (pending, replaced, rejected,
    # unpaid ...), each newest first as before; expired policies last, ordered by when coverage ended
    # (end_time, most recent first, oldest last; t455u). A policy still stored 'active' whose end_time has passed counts as expired, exactly as
    # policy_dict shows it. Ordered in SQL before LIMIT/OFFSET so paging keeps the same order.
    tier = f"CASE WHEN p.status = 'expired' OR {lapsed} THEN 2 WHEN p.status = 'active' THEN 0 ELSE 1 END"
    expired_end = (f"CASE WHEN p.status = 'expired' OR {lapsed} "
                   "THEN COALESCE(NULLIF(p.end_time, 0), p.paid_at, p.created_at) END")
    expired_id = f"CASE WHEN p.status = 'expired' OR {lapsed} THEN p.id END"
    rows = conn.execute(
        f"SELECT * FROM policies p WHERE {where} ORDER BY {tier} ASC, {expired_end} DESC, {expired_id} DESC, "
        f"p.id DESC LIMIT ? OFFSET ?",
        (params if count_params is None else count_params) + [now, now, now, limit, offset]).fetchall()
    items = mark_monitored(conn, [policy_dict(r, now) for r in rows])   # OIB-140
    for d, r in zip(items, rows):   # OIB-148: Owner Dashboard Policies "Expiration" column
        d["expiration_at"] = policy_expiration_at(r)
    return _paged_result(items, total, flt)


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
    return _paged_result(mark_monitored(conn, [claim_dict(r) for r in rows]), total, flt)   # OIB-140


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


def _loyalty_tier(qualifying):
    """(tier name, bonus, premium still needed for the next tier or None) for the loyalty report."""
    name, bonus = loyalty_tier_for(qualifying)
    nxt = loyalty_next_tier(qualifying)
    return name, bonus, (nxt[1] - qualifying if nxt else None)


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
        ("loyalty_summary", "Loyalty summary", "Qualifying premium (completed, claim-free policies, last 90 days), loyalty tier and bonus per player."),
        ("qualifying_premium_by_customer", "Qualifying premium by customer and policy type",
         "Loyalty qualifying premium per customer and policy type: Xanax paid for completed, claim-free policies whose "
         "coverage ended in the 90 days up to the 'to' date (or now). Same rule as the loyalty tiers; the customer total "
         "and tier are shown on every row. Filters: player, policy type, 'to' date."),
        ("sales_by_loyalty_tier", "Policy sales by loyalty tier",
         "Share of policy sales (count and premium) by the buyer's loyalty tier when the policy was paid. Sales = paid, "
         "activated policies; test purchases, rejected, refunded and unpaid policies are excluded. Policies sold before "
         "tier tracking started show as 'unknown'. The date range is the policy paid date."),
        ("loyalty_bonus_expenses", "Loyalty bonus expenses",
         "Loyalty bonus actually paid out on paid claims, separate from the base payout, by policy type. Bonus share = "
         "bonus / (base + bonus) over claims whose split is known; claims paid before the split was stored and "
         "without a breakdown count as bonus-unknown. An owner-set payout override counts as all base. The date "
         "range is the claim date."),
        ("loss_ratio_by_loyalty_tier", "Loss ratio by loyalty tier",
         "Per buyer tier at purchase: premiums collected, paid claim payouts including the loyalty bonus, loss ratio = "
         "payouts / premiums, and profit = premium - payouts. Policies in the date range; payouts are the paid claims "
         "on those policies. Test, rejected, refunded and unpaid policies excluded. The date range is the policy paid date."),
        ("avg_covered_doses_by_type", "Average covered doses by policy type",
         "Per policy type: average doses a policy covered or used. Tracked = Monthly Protection dose counter, or the Xanax "
         "taken since activation recorded on the policy's claim; otherwise the policy type's dose limit (Weekly 21, "
         "Single Xanax 1, Energy Stack Protection 4, Happy Jump Protection 4 Xanax + 1 Ecstasy = 5, Monthly Protection 85, Single Ecstasy 1). "
         "Types with no tracked doses and no limit are unknown and left out of the average. The date range is the policy paid date."),
        ("claim_frequency", "First vs second claim frequency",
         "Per policy type: policies sold, policies with at least 1 claim and at least 2 claims (denied claims do not "
         "count), the rates, the share of claimed policies that claimed twice, and paid payouts on 1st vs 2nd claims. The date range is the policy paid date."),
        ("profitability_by_multiplier", "Profitability by policy multiplier",
         "Per policy type and multiplier (1x, 2x, ...): policies sold, premium collected, paid payouts including the "
         "bonus, profit = premium - payouts, loss ratio and profit per policy. Test, rejected, refunded and unpaid "
         "policies excluded. The date range is the policy paid date."),
        ("retention_by_loyalty_tier", "Customer retention by loyalty tier",
         "Per buyer tier at purchase: of the sold policies bought in that tier, the share whose buyer bought another "
         "policy within 30 / 90 days (a re-buy counts). Only purchases at least 30 / 90 days old are counted. Customer "
         "columns count each customer once per tier. Tier-less (older) purchases show as 'unknown'. The date range is the policy paid date."),
        ("player_summary", "Per-player summary", "Policies bought, premiums paid, claims, payouts and net per player."),
        ("odx_policies", "Overdose X policies", "Policies with Overdose X at purchase: detected from the player's key, or self-declared (odx_source column)."),
        ("claims", "Claims list", "Searchable claims list (same filters as the dashboard)."),
        ("policies", "Policies list", "Searchable policies list."),
        ("payments", "Payments list", "Searchable policy payments (pending and received)."),
        ("unmatched", "Unmatched-payments list", "Searchable unmatched-payments list."),
        ("visitors", "Visitors",
         "Page views and daily unique visitors of the main page, per UTC (TCT) day. Obvious bots, the owner (excluded "
         "browser or IP), API calls and static files are not counted. 'Daily unique visitors' is the sum of each day's "
         "unique visitors, so someone visiting on several days counts once per day. Use the From / To filters for a "
         "date range. Exclusion and reset: Settings > Visitors."),
        ("faction_referrals", "Referrals by faction",
         "Referred customers grouped by their faction (from their newest policy; no faction or unknown is its own group): "
         "referred customers (referral recorded in the date range), their paid policies and premiums, referral "
         "commissions credited on those policies, referral rewards paid and still queued (by the receiving player's "
         "faction), and claims paid on their policies. Test, rejected, refunded and unpaid policies are excluded. "
         "The date range applies to each item's own date; empty = all time."),
    ]


REPORT_NAMES = [n for n, _, _ in report_spec()]


def _rows_from_claims(items, include_outcome=True):
    rows, cols = [], ["claim_id", "status", "status_label", "player_id", "player_name", "policy_id",
                      "policy_type", "drug", "od_time", "payout", "formula", "send_line", "send_url",
                      "odx_source", "odx_summary", "verification", "note", "source", "created_at", "paid_at"]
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
            "odx_source": c.get("odx_source") or "", "odx_summary": c.get("odx_summary") or "", "verification": c.get("verification") or "",
            "note": c.get("note") or "", "source": c.get("source"),
            "created_at": c.get("created_at"), "paid_at": c.get("paid_at"),
        })
    return cols, rows


# ----------------------------------------------------------------------------- loyalty / profitability metric reports
def _pct(n, d):
    return round(100.0 * n / d, 2) if d else None


def _ratio(n, d):
    return round(n / d, 4) if d else None


def _tier_label(r):
    return _policy_field(r, "loyalty_tier_at_purchase") or UNKNOWN_TIER


def _tier_order():
    """Base, Silver, Gold (lowest to highest), then unknown."""
    return [LOYALTY_BASE_NAME] + [n for _, _, n in reversed(LOYALTY_TIERS)] + [UNKNOWN_TIER]


def _sold_policies_with_claims(conn, use):
    """Sold policies matching the owner filters (financial base) and their claims, keyed by policy id."""
    params = []
    where = _policy_where(use, params, include_claim_status=False) + " AND " + SOLD_POLICY_SQL
    pols = conn.execute(f"SELECT p.* FROM policies p WHERE {where} ORDER BY p.id", params).fetchall()
    claims = collections.defaultdict(list)
    for c in conn.execute(f"SELECT c.* FROM claims c WHERE c.policy_id IN (SELECT p.id FROM policies p WHERE {where})", params):
        claims[c["policy_id"]].append(c)
    return pols, claims


def _paid(cs):
    return [c for c in cs if c["status"] == "paid" and c["payout"] is not None]


def _policy_mult(r):
    m = _policy_field(r, "multiplier")
    return int(m) if m is not None else policy_multiplier(r["policy_type"], r["premium"])


def _metric_qualifying_premium(conn, use, now):
    at = use.get("date_to") or now
    params = [at, at - LOYALTY_WINDOW_DAYS * 86400]
    where = _player_match_sql("p.player_name", "p.player_id", use.get("q"), params)
    if use.get("policy_type"):
        where += " AND p.policy_type = ?"
        params.append(use["policy_type"])
    db_rows = conn.execute(
        f"""SELECT p.player_id, MAX(p.player_name) AS player_name, p.policy_type, COUNT(*) AS policies,
                   COALESCE(SUM(p.premium), 0) AS qualifying_premium
            FROM policies p WHERE {QUALIFYING_POLICY_SQL} AND {where}
            GROUP BY p.player_id, p.policy_type ORDER BY player_name COLLATE NOCASE, p.player_id, p.policy_type""", params).fetchall()
    cols = ["player_id", "player_name", "policy_type", "policies", "qualifying_premium",
            "customer_qualifying_premium", "tier", "bonus_per_claim"]
    totals_cache, rows = {}, []
    for r in db_rows:
        pid = r["player_id"]
        if pid not in totals_cache:
            totals_cache[pid] = loyalty_at(conn, pid, at)[0]
        tot = totals_cache[pid]
        name, bonus = loyalty_tier_for(tot)
        rows.append({"player_id": pid, "player_name": r["player_name"], "policy_type": r["policy_type"],
                     "policies": r["policies"], "qualifying_premium": r["qualifying_premium"],
                     "customer_qualifying_premium": tot, "tier": name, "bonus_per_claim": bonus})
    totals = {"customers": len({r["player_id"] for r in rows}), "policies": sum(r["policies"] for r in rows),
              "qualifying_premium": sum(r["qualifying_premium"] for r in rows), "at": at}
    return cols, rows, totals


def _metric_sales_by_tier(conn, use, now):
    pols, _ = _sold_policies_with_claims(conn, use)
    agg = {t: {"n": 0, "prem": 0} for t in _tier_order()}
    for r in pols:
        a = agg[_tier_label(r)]
        a["n"] += 1
        a["prem"] += r["premium"] or 0
    n_all, prem_all = len(pols), sum(a["prem"] for a in agg.values())
    cols = ["tier", "policies_sold", "pct_of_sales", "premium_collected", "pct_of_premium"]
    rows = [{"tier": t, "policies_sold": a["n"], "pct_of_sales": _pct(a["n"], n_all), "premium_collected": a["prem"],
             "pct_of_premium": _pct(a["prem"], prem_all)}
            for t, a in agg.items() if a["n"] or t != UNKNOWN_TIER]
    return cols, rows, {"policies_sold": n_all, "premium_collected": prem_all}


def _metric_bonus_expenses(conn, use, now):
    params = []
    where = _claim_where({**use, "which": "all", "claim_status": "paid"}, params, which="all") + " AND " + SOLD_POLICY_SQL
    agg = {}
    for r in conn.execute(f"""SELECT c.payout, c.base_payout, c.loyalty_bonus, p.policy_type FROM claims c
                              JOIN policies p ON p.id = c.policy_id WHERE {where}""", params):
        a = agg.setdefault(r["policy_type"], {"claims": 0, "total": 0, "base": 0, "bonus": 0, "with_bonus": 0, "unknown": 0,
                                              "known_total": 0})
        a["claims"] += 1
        a["total"] += r["payout"] or 0
        if r["loyalty_bonus"] is None:
            a["unknown"] += 1
        else:
            a["base"] += r["base_payout"] or 0
            a["bonus"] += r["loyalty_bonus"]
            a["known_total"] += (r["base_payout"] or 0) + r["loyalty_bonus"]
            a["with_bonus"] += 1 if r["loyalty_bonus"] > 0 else 0
    cols = ["policy_type", "claims_paid", "total_payout", "base_payout", "loyalty_bonus", "bonus_pct_of_payout",
            "claims_with_bonus", "claims_bonus_unknown"]
    rows = [{"policy_type": t, "claims_paid": a["claims"], "total_payout": a["total"], "base_payout": a["base"],
             "loyalty_bonus": a["bonus"], "bonus_pct_of_payout": _pct(a["bonus"], a["known_total"]),
             "claims_with_bonus": a["with_bonus"], "claims_bonus_unknown": a["unknown"]} for t, a in sorted(agg.items())]
    known_total = sum(a["known_total"] for a in agg.values())
    totals = {"claims_paid": sum(a["claims"] for a in agg.values()), "total_payout": sum(a["total"] for a in agg.values()),
              "base_payout": sum(a["base"] for a in agg.values()), "loyalty_bonus": sum(a["bonus"] for a in agg.values()),
              "claims_with_bonus": sum(a["with_bonus"] for a in agg.values()),
              "claims_bonus_unknown": sum(a["unknown"] for a in agg.values())}
    totals["bonus_pct_of_payout"] = _pct(totals["loyalty_bonus"], known_total)
    return cols, rows, totals


def _metric_loss_by_tier(conn, use, now):
    pols, claims = _sold_policies_with_claims(conn, use)
    agg = {t: {"n": 0, "prem": 0, "claims": 0, "pay": 0, "bonus": 0} for t in _tier_order()}
    for r in pols:
        a = agg[_tier_label(r)]
        a["n"] += 1
        a["prem"] += r["premium"] or 0
        for c in _paid(claims.get(r["id"], [])):
            a["claims"] += 1
            a["pay"] += c["payout"]
            a["bonus"] += c["loyalty_bonus"] or 0
    cols = ["tier", "policies_sold", "premiums_collected", "claims_paid", "payouts", "loyalty_bonus", "loss_ratio", "profit"]
    rows = [{"tier": t, "policies_sold": a["n"], "premiums_collected": a["prem"], "claims_paid": a["claims"],
             "payouts": a["pay"], "loyalty_bonus": a["bonus"], "loss_ratio": _ratio(a["pay"], a["prem"]),
             "profit": a["prem"] - a["pay"]} for t, a in agg.items() if a["n"] or t != UNKNOWN_TIER]
    prem, pay = sum(a["prem"] for a in agg.values()), sum(a["pay"] for a in agg.values())
    totals = {"policies_sold": len(pols), "premiums_collected": prem, "claims_paid": sum(a["claims"] for a in agg.values()),
              "payouts": pay, "loyalty_bonus": sum(a["bonus"] for a in agg.values()), "loss_ratio": _ratio(pay, prem),
              "profit": prem - pay}
    return cols, rows, totals


def covered_dose_limit(ptype):
    """Doses a policy type covers when none are tracked: dose cap, max doses, number of stack tiers, else a fixed count."""
    cfg = POLICIES.get(ptype, {})
    if ptype == "fulljump":   # t425u: dose_cap 4 counts Xanax only; the covered-dose figure stays 4 Xanax + 1 Ecstasy
        return 5
    if cfg.get("dose_cap"):
        return int(cfg["dose_cap"])
    if cfg.get("max_doses"):
        return int(cfg["max_doses"])
    if ptype in PAYOUT_TIERS:
        return len(PAYOUT_TIERS[ptype])
    return {"fulljump": 5, "ecstasy": 1}.get(ptype)


def _covered_doses(r, cs):
    """(doses, basis) for one policy: 'tracked' = recorded dose counter / Xanax taken at claim time, 'limit' = the
    policy type's dose limit, 'unknown' = neither."""
    if int(_policy_field(r, "dose_cap", 0) or 0) > 0 and _policy_field(r, "doses_used") is not None:
        return int(r["doses_used"]), "tracked"
    deltas = []
    for c in cs:
        if c["status"] == "rejected" or not c["verify_json"]:
            continue
        try:
            d = json.loads(c["verify_json"]).get("drug_delta")
        except (TypeError, ValueError, AttributeError):
            d = None
        if isinstance(d, int) and not isinstance(d, bool) and d >= 0:
            deltas.append(d)
    if deltas:
        return max(deltas), "tracked"
    limit = covered_dose_limit(r["policy_type"])
    return (limit, "limit") if limit else (None, "unknown")


def _metric_avg_doses(conn, use, now):
    pols, claims = _sold_policies_with_claims(conn, use)
    agg = {}
    for r in pols:
        a = agg.setdefault(r["policy_type"], {"n": 0, "tracked": [], "limit": [], "unknown": 0})
        a["n"] += 1
        d, basis = _covered_doses(r, claims.get(r["id"], []))
        if basis == "tracked":
            a["tracked"].append(d)
        elif basis == "limit":
            a["limit"].append(d)
        else:
            a["unknown"] += 1
    cols = ["policy_type", "policies", "avg_covered_doses", "tracked_policies", "avg_tracked_doses", "limit_policies",
            "dose_limit", "unknown_policies"]
    rows = []
    for t, a in sorted(agg.items()):
        allv = a["tracked"] + a["limit"]
        rows.append({"policy_type": t, "policies": a["n"],
                     "avg_covered_doses": round(sum(allv) / len(allv), 2) if allv else None,
                     "tracked_policies": len(a["tracked"]),
                     "avg_tracked_doses": round(sum(a["tracked"]) / len(a["tracked"]), 2) if a["tracked"] else None,
                     "limit_policies": len(a["limit"]), "dose_limit": covered_dose_limit(t), "unknown_policies": a["unknown"]})
    return cols, rows, {"policies": sum(r["policies"] for r in rows)}


def _metric_claim_frequency(conn, use, now):
    pols, claims = _sold_policies_with_claims(conn, use)
    agg = {}
    for r in pols:
        a = agg.setdefault(r["policy_type"], {"n": 0, "c1": 0, "c2": 0, "pay1": 0, "pay2": 0})
        live = [c for c in claims.get(r["id"], []) if c["status"] != "rejected"]
        a["n"] += 1
        a["c1"] += 1 if len(live) >= 1 else 0
        a["c2"] += 1 if len(live) >= 2 else 0
        for c in _paid(live):
            if (c["claim_ordinal"] or 1) >= 2:
                a["pay2"] += c["payout"]
            else:
                a["pay1"] += c["payout"]
    cols = ["policy_type", "policies_sold", "policies_with_1plus_claims", "first_claim_rate_pct",
            "policies_with_2plus_claims", "second_claim_rate_pct", "second_given_first_pct",
            "paid_payout_first_claims", "paid_payout_second_claims"]

    def row(label, a):
        return {"policy_type": label, "policies_sold": a["n"], "policies_with_1plus_claims": a["c1"],
                "first_claim_rate_pct": _pct(a["c1"], a["n"]), "policies_with_2plus_claims": a["c2"],
                "second_claim_rate_pct": _pct(a["c2"], a["n"]), "second_given_first_pct": _pct(a["c2"], a["c1"]),
                "paid_payout_first_claims": a["pay1"], "paid_payout_second_claims": a["pay2"]}
    rows = [row(t, a) for t, a in sorted(agg.items())]
    allv = {k: sum(a[k] for a in agg.values()) for k in ("n", "c1", "c2", "pay1", "pay2")}
    totals = {k: v for k, v in row("ALL", allv).items() if k != "policy_type"}
    return cols, rows, totals


def _metric_profit_by_multiplier(conn, use, now):
    pols, claims = _sold_policies_with_claims(conn, use)
    agg = {}
    for r in pols:
        m = _policy_mult(r)
        a = agg.setdefault((r["policy_type"], m), {"n": 0, "prem": 0, "claims": 0, "pay": 0})
        a["n"] += 1
        a["prem"] += r["premium"] or 0
        for c in _paid(claims.get(r["id"], [])):
            a["claims"] += 1
            a["pay"] += c["payout"]
    cols = ["policy_type", "multiplier", "policies_sold", "premium_collected", "claims_paid", "payouts", "profit",
            "loss_ratio", "profit_per_policy"]
    rows = []
    for (t, m), a in sorted(agg.items(), key=lambda kv: (kv[0][0], kv[0][1] if kv[0][1] is not None else 10 ** 6)):
        rows.append({"policy_type": t, "multiplier": m if m is not None else UNKNOWN_TIER, "policies_sold": a["n"],
                     "premium_collected": a["prem"], "claims_paid": a["claims"], "payouts": a["pay"],
                     "profit": a["prem"] - a["pay"], "loss_ratio": _ratio(a["pay"], a["prem"]),
                     "profit_per_policy": round((a["prem"] - a["pay"]) / a["n"], 2) if a["n"] else None})
    prem, pay = sum(a["prem"] for a in agg.values()), sum(a["pay"] for a in agg.values())
    n = sum(a["n"] for a in agg.values())
    totals = {"policies_sold": n, "premium_collected": prem, "claims_paid": sum(a["claims"] for a in agg.values()),
              "payouts": pay, "profit": prem - pay, "loss_ratio": _ratio(pay, prem),
              "profit_per_policy": round((prem - pay) / n, 2) if n else None}
    return cols, rows, totals


RETENTION_WINDOWS_DAYS = (30, 90)


def _metric_retention(conn, use, now):
    pols, _ = _sold_policies_with_claims(conn, use)
    buys = collections.defaultdict(list)   # every sale per player (no date filter, so repeat buys after the range count)
    for r in conn.execute(f"SELECT p.player_id, p.paid_at, p.id FROM policies p WHERE {SOLD_POLICY_SQL} ORDER BY p.paid_at, p.id"):
        buys[r["player_id"]].append((r["paid_at"], r["id"]))
    agg = {t: {"purchases": 0, "customers": set(), **{f"elig{d}": 0 for d in RETENTION_WINDOWS_DAYS},
               **{f"rep{d}": 0 for d in RETENTION_WINDOWS_DAYS},
               **{f"celig{d}": set() for d in RETENTION_WINDOWS_DAYS}, **{f"crep{d}": set() for d in RETENTION_WINDOWS_DAYS}}
           for t in _tier_order()}
    for r in pols:
        a = agg[_tier_label(r)]
        a["purchases"] += 1
        a["customers"].add(r["player_id"])
        me = (r["paid_at"], r["id"])
        later = [t for t, i in buys[r["player_id"]] if (t, i) > me]
        for d in RETENTION_WINDOWS_DAYS:
            if r["paid_at"] + d * 86400 > now:
                continue   # window not over yet: not counted either way
            repeat = any(t - r["paid_at"] <= d * 86400 for t in later)
            a[f"elig{d}"] += 1
            a[f"rep{d}"] += 1 if repeat else 0
            a[f"celig{d}"].add(r["player_id"])
            if repeat:
                a[f"crep{d}"].add(r["player_id"])
    cols = ["tier", "purchases", "customers"]
    for d in RETENTION_WINDOWS_DAYS:
        cols += [f"eligible_purchases_{d}d", f"repeat_purchases_{d}d", f"retention_{d}d_pct",
                 f"eligible_customers_{d}d", f"repeat_customers_{d}d", f"customer_retention_{d}d_pct"]
    rows = []
    for t, a in agg.items():
        if not a["purchases"] and t == UNKNOWN_TIER:
            continue
        row = {"tier": t, "purchases": a["purchases"], "customers": len(a["customers"])}
        for d in RETENTION_WINDOWS_DAYS:
            row[f"eligible_purchases_{d}d"] = a[f"elig{d}"]
            row[f"repeat_purchases_{d}d"] = a[f"rep{d}"]
            row[f"retention_{d}d_pct"] = _pct(a[f"rep{d}"], a[f"elig{d}"])
            row[f"eligible_customers_{d}d"] = len(a[f"celig{d}"])
            row[f"repeat_customers_{d}d"] = len(a[f"crep{d}"])
            row[f"customer_retention_{d}d_pct"] = _pct(len(a[f"crep{d}"]), len(a[f"celig{d}"]))
        rows.append(row)
    totals = {"purchases": len(pols), "customers": len({r["player_id"] for r in pols})}
    return cols, rows, totals


METRIC_REPORTS = {
    "qualifying_premium_by_customer": _metric_qualifying_premium,
    "sales_by_loyalty_tier": _metric_sales_by_tier,
    "loyalty_bonus_expenses": _metric_bonus_expenses,
    "loss_ratio_by_loyalty_tier": _metric_loss_by_tier,
    "avg_covered_doses_by_type": _metric_avg_doses,
    "claim_frequency": _metric_claim_frequency,
    "profitability_by_multiplier": _metric_profit_by_multiplier,
    "retention_by_loyalty_tier": _metric_retention,
}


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
                "created_at", "paid_at", "end_time", "claims_used", "max_claims", "has_overdose_x", "odx_source",
                "faction_id", "faction_name", "message",
                "multiplier", "owner_manual", "manual_note"]   # OIB-154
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
                "event_time", "created_at", "note", "policy_id", "resolved_at", "resolved_via"]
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
                "refund_status": st, "refunded_at": r["refunded_at"], "reason": rename_policy_display(r["note"]),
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
        cols = ["player_id", "player_name", "qualifying_premium", "tier", "bonus", "window_days"]
        rows = []
        for r in players:
            qualifying, bonus = loyalty_at(conn, r["player_id"], at)
            tier, bonus, _ = _loyalty_tier(qualifying)
            rows.append({
                "player_id": r["player_id"], "player_name": r["player_name"],
                "qualifying_premium": qualifying, "tier": tier, "bonus": bonus,
                "window_days": LOYALTY_WINDOW_DAYS,
            })
        totals = {"players": len(rows), "at": at}

    elif name in METRIC_REPORTS:
        # The date range is the policy's paid (sale) date, or the claim date for the bonus report.
        mu = {**use, "date_field": "claim" if name == "loyalty_bonus_expenses" else "activated"}
        cols, rows, totals = METRIC_REPORTS[name](conn, mu, now)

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
    elif name == "visitors":   # t341u
        cols = list(VISITOR_REPORT_COLUMNS)
        rows = visitor_rows(conn, use.get("date_from"), use.get("date_to"))
        totals = {"page_views": sum(r["page_views"] for r in rows),
                  "daily_unique_visitors": sum(r["daily_unique_visitors"] for r in rows), "days": len(rows)}
    elif name == "faction_referrals":   # t340u
        cols = list(FACTION_REPORT_COLUMNS)
        rows = faction_referral_rows(conn, use.get("date_from"), use.get("date_to"))
        totals = faction_referral_totals(rows)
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


# t442u: configured Xanax price ($ per Xanax) used for claims and paid Happy Jump refunds, "until further notice".
# Change DEFAULT_XANAX_PRICE_USD here, or set the settings row 'xanax_price_usd' (whole $ per Xanax) to override it
# without a code change. The owner can still set a custom price on any single paid claim (price_source 'manual').
DEFAULT_XANAX_PRICE_USD = 870_000
XANAX_PRICE_SETTING = "xanax_price_usd"


def configured_xanax_price(conn=None):
    """The configured price per Xanax (whole $): settings 'xanax_price_usd' if it holds a valid price, else
    DEFAULT_XANAX_PRICE_USD."""
    own = conn is None
    if own:
        conn = db()
    try:
        raw = get_setting(conn, XANAX_PRICE_SETTING, None)
    finally:
        if own:
            conn.close()
    try:
        v = int(str(raw).strip().replace(",", "").lstrip("$")) if raw is not None else None
    except ValueError:
        v = None
    if v is not None and 1 <= v <= MAX_XANAX_PRICE:
        return v
    return DEFAULT_XANAX_PRICE_USD


def claim_xanax_price(conn):
    """Price recorded when a claim or Happy Jump refund is marked paid (t442u): always the configured price
    (settings 'xanax_price_usd' or DEFAULT_XANAX_PRICE_USD), so the owner never has to enter it per claim.
    Returns (price, price_source)."""
    return configured_xanax_price(conn), "default"


def action_pay_claim(conn, claim_id, now):
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] != "pending":
        return False, f"Claim #{claim_id} is '{r['status']}'; only claims to pay can be marked paid."
    # Snapshot the Xanax market price for the owner stats. Looked up before the UPDATE so no DB write lock is held
    # during the network call; a failed lookup leaves the price NULL and the claim is still paid.
    price, source = claim_xanax_price(conn)
    usd = r["payout"] * price if price is not None and r["payout"] is not None else None
    # Conditional update: if two requests race, only one moves the claim from 'pending' to 'paid'.
    if conn.execute("""UPDATE claims SET status = 'paid', paid_at = ?, xanax_price_usd = ?, usd_value = ?,
                       price_source = ?, price_recorded_at = ? WHERE id = ? AND status = 'pending'""",
                    (now, price, usd, source if usd is not None else None, now if usd is not None else None,
                     claim_id)).rowcount != 1:
        return False, f"Claim #{claim_id} was already marked paid."
    # t327u: one payout per overdose, whatever path filed it (same detected counter, or the same overdose time)
    dup = next((o for o in conn.execute("SELECT * FROM claims WHERE player_id = ? AND id != ? AND status = 'paid' ORDER BY id",
                                         (r["player_id"], claim_id)) if _claims_same_overdose(r, o, text=False)), None)
    if dup:  # same overdose already paid on another claim: undo (one payout per overdose)
        conn.execute("""UPDATE claims SET status = 'pending', paid_at = NULL, xanax_price_usd = NULL, usd_value = NULL,
                        price_source = NULL, price_recorded_at = NULL WHERE id = ?""", (claim_id,))
        return False, f"Claim #{claim_id} is for an overdose already paid by claim #{dup['id']}; not marked paid."
    name = conn.execute("SELECT player_name FROM policies WHERE id = ?", (r["policy_id"],)).fetchone()
    info = send_xanax_info(r["player_id"], name["player_name"] if name else None, r["payout"])
    return True, f"Claim #{claim_id} marked paid ({r['payout']} Xanax). {info['send_line']}\n{info['send_url']}"


XANAX_PRICE_860K_MIGRATION_KEY = "migration_xanax_price_860k_v1"


def migrate_xanax_price_860k(conn):
    """One-time: set the configured Xanax price to $860,000 and revalue existing USD amounts at that price,
    including previously recorded manual and market prices. Later owner changes survive restarts.
    The legacy Torn market lookup (fetch_xanax_price) never writes the configured price."""
    if get_setting(conn, XANAX_PRICE_860K_MIGRATION_KEY):
        return
    price = 860_000
    now = int(time.time())
    counts = {}
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT xanax_price_860k")
    try:
        if not get_setting(conn, XANAX_PRICE_860K_MIGRATION_KEY):
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (XANAX_PRICE_SETTING, str(price)))
            for table, amount in (("claims", "payout"), ("policy_refunds", "amount_xanax"),
                                  ("referral_rewards", "amount_xanax")):
                cur = conn.execute(
                    f"""UPDATE {table}
                        SET xanax_price_usd = ?, usd_value = CAST(COALESCE({amount}, 0) AS INTEGER) * ?,
                            price_source = 'backfill', price_recorded_at = ?
                        WHERE (status = 'paid' AND {amount} IS NOT NULL)
                           OR usd_value IS NOT NULL OR xanax_price_usd IS NOT NULL""",
                    (price, price, now))
                counts[table] = cur.rowcount
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                         (XANAX_PRICE_860K_MIGRATION_KEY, json.dumps({"at": now, "price": price, "updated": counts})))
        conn.execute("RELEASE SAVEPOINT xanax_price_860k")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT xanax_price_860k")
        conn.execute("RELEASE SAVEPOINT xanax_price_860k")
        if own_tx:
            conn.rollback()
        raise
    if own_tx:
        conn.commit()
    log.info("Xanax price migration to $860,000 complete: %s", counts)


XANAX_PRICE_870K_MIGRATION_KEY = "migration_xanax_price_870k_v1"


def migrate_xanax_price_870k(conn):
    """One-time: set the configured Xanax price to $870,000 and revalue existing USD amounts at that price,
    including previously recorded manual and market prices. Later owner changes survive restarts.
    The legacy Torn market lookup (fetch_xanax_price) never writes the configured price."""
    if get_setting(conn, XANAX_PRICE_870K_MIGRATION_KEY):
        return
    price = 870_000
    now = int(time.time())
    counts = {}
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT xanax_price_870k")
    try:
        if not get_setting(conn, XANAX_PRICE_870K_MIGRATION_KEY):
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (XANAX_PRICE_SETTING, str(price)))
            for table, amount in (("claims", "payout"), ("policy_refunds", "amount_xanax"),
                                  ("referral_rewards", "amount_xanax")):
                cur = conn.execute(
                    f"""UPDATE {table}
                        SET xanax_price_usd = ?, usd_value = CAST(COALESCE({amount}, 0) AS INTEGER) * ?,
                            price_source = 'backfill', price_recorded_at = ?
                        WHERE (status = 'paid' AND {amount} IS NOT NULL)
                           OR usd_value IS NOT NULL OR xanax_price_usd IS NOT NULL""",
                    (price, price, now))
                counts[table] = cur.rowcount
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                         (XANAX_PRICE_870K_MIGRATION_KEY, json.dumps({"at": now, "price": price, "updated": counts})))
        conn.execute("RELEASE SAVEPOINT xanax_price_870k")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT xanax_price_870k")
        conn.execute("RELEASE SAVEPOINT xanax_price_870k")
        if own_tx:
            conn.rollback()
        raise
    if own_tx:
        conn.commit()
    log.info("Xanax price migration to $870,000 complete: %s", counts)


MAX_XANAX_PRICE = 100_000_000


def action_set_claim_price(conn, claim_id, price, now):
    """Owner override: set the Xanax price ($ each) on a PAID claim (fills in unknown prices or corrects one)."""
    bad = "Price must be a whole number of dollars per Xanax."
    if isinstance(price, bool):
        return False, bad
    if isinstance(price, float) and price.is_integer():
        price = int(price)
    if not isinstance(price, int):
        raw = str(price if price is not None else "").strip().lstrip("$").replace(",", "")
        if not raw.isdigit():
            return False, bad
        price = int(raw)
    if price < 1 or price > MAX_XANAX_PRICE:
        return False, f"Price must be between 1 and {MAX_XANAX_PRICE:,}."
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] != "paid":
        return False, f"Claim #{claim_id} is '{r['status']}'; a price can only be set on a paid claim."
    usd = (r["payout"] or 0) * price
    conn.execute("""UPDATE claims SET xanax_price_usd = ?, usd_value = ?, price_source = 'manual',
                    price_recorded_at = ? WHERE id = ?""", (price, usd, now, claim_id))
    return True, f"Claim #{claim_id}: Xanax price set to ${price:,} each ({r['payout'] or 0} Xanax = ${usd:,})."


def action_reject_claim(conn, claim_id, reason, now):
    reason = str(reason or "").strip()[:300]
    if not reason:
        return False, "A reason is required."
    r = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if r is None:
        return False, "Claim not found."
    if r["status"] not in ("pending", "needs_review"):
        return False, f"Claim #{claim_id} is '{r['status']}' and can't be denied."
    if conn.execute("UPDATE claims SET status = 'rejected', reason = ?, reviewed_at = ? WHERE id = ? AND status IN ('pending', 'needs_review')",
                    (reason, now, claim_id)).rowcount != 1:
        return False, f"Claim #{claim_id} changed meanwhile and can't be denied."
    # a rejected claim gives the policy its claim back
    conn.execute("UPDATE policies SET claims_used = MAX(0, claims_used - 1) WHERE id = ?", (r["policy_id"],))
    return True, f"Claim #{claim_id} denied."


# t327u: an owner payout override above this multiple of the calculated payout needs an explicit force flag
# (dashboard/API: "force_override": true; CLI: approve <id> <payout> force). Guards against typos such as 300 for 30.
MAX_OVERRIDE_FACTOR = 2


def action_approve_claim(conn, claim_id, now, drug=None, payout=None, odx=None, tier=None, force=False):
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
    use_tier = None
    if pol["policy_type"] in PAYOUT_TIERS:
        n = len(PAYOUT_TIERS[pol["policy_type"]])
        if tier not in (None, ""):
            use_tier = to_int(str(tier).lower().replace("tier=", "").replace("tier", ""))
            if use_tier is None or not 1 <= use_tier <= n:
                return False, f"Tier must be 1-{n}."
        else:
            old = json.loads(r["payout_json"]) if r["payout_json"] else {}
            use_tier = old.get("tier")
        if use_tier is None and payout is None:
            return False, f"Tier unknown for claim #{claim_id}: approve with a tier (1-{n}) or a payout."
    elif tier not in (None, ""):
        return False, "Tier only applies to Energy Stack Protection claims."
    total, breakdown = calc_payout(conn, pol, drug, r["created_at"], odx=odx_flag, tier=use_tier)
    if payout is not None:
        p = to_int(payout)
        if p is None or p < 0:
            return False, "Payout override must be a whole number of Xanax."
        ref = max(0, int(total or 0))
        if pol["policy_type"] in PAYOUT_TIERS and use_tier is None:   # tier unknown: compare with the top tier
            ref = max(int(calc_payout(conn, pol, drug, r["created_at"], odx=odx_flag, tier=k)[0] or 0)
                      for k in range(1, len(PAYOUT_TIERS[pol["policy_type"]]) + 1))
        cap = ref * MAX_OVERRIDE_FACTOR
        if p > cap and not force:
            return False, (f"Payout override {p} is more than {MAX_OVERRIDE_FACTOR}x this policy's payout ({ref} Xanax). "
                           f"If that is really intended, confirm it: CLI  approve {claim_id} {p} force  "
                           "(API: \"force_override\": true).")
        breakdown["override"] = p
        breakdown["calculated_total"] = total
        total = breakdown["total"] = p
    if conn.execute("""UPDATE claims SET status = 'pending', drug = ?, payout = ?, payout_json = ?, reviewed_at = ?
                    WHERE id = ? AND status = 'needs_review'""", (drug, total, json.dumps(breakdown), now, claim_id)).rowcount != 1:
        return False, f"Claim #{claim_id} changed meanwhile; only claims needing review can be approved."
    stamp_claim(conn, claim_id)
    return True, f"Claim #{claim_id} approved: {total} Xanax to pay."


def action_unmatched(conn, item_id, new_status, note, now, via="owner"):
    r = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (item_id,)).fetchone()
    if r is None:
        return False, "Unmatched payment not found."
    if r["status"] != "open":
        return False, f"Unmatched payment #{item_id} is already '{r['status']}'."
    conn.execute("UPDATE unmatched_payments SET status = ?, note = ?, resolved_at = ?, resolved_via = ? WHERE id = ?",
                 (new_status, (str(note or "").strip()[:300] or None), now, via, item_id))
    return True, f"Unmatched payment #{item_id} marked {new_status}."


# ----------------------------------------------------------------------------- credit an unmatched payment (t245u)
# "Credit" turns an open unmatched payment into a paid policy: the owner picks one of the sender's pending/unpaid
# policies, or (when the payment itself carries a valid policy code + amount) creates the policy from the payment.
# Both go through activate(), exactly like `python app.py confirm`: coverage starts when the owner credits it (never
# back-dated to the payment, so an overdose between the payment and the credit is not covered), terms/payout version are
# the current ones stored on the new row (or the registered row's own terms), and the baseline snapshot is taken from
# the owner key's public personalstats right after (snapshot_after_activation). The unmatched row becomes 'credited'.
def _credit_sender_policies(conn, u):
    who, arg = _sender_clause({"sender_id": u["sender_id"], "sender_name": u["sender_name"] or ""})
    return conn.execute(f"SELECT * FROM policies WHERE status IN ('pending', 'unpaid') AND paid_at IS NULL AND test_mode = 0 "
                        f"AND {who} ORDER BY id DESC", (arg,)).fetchall()


def _credit_warnings(u, pol):
    w = []
    if u["qty"] != pol["premium"]:
        w.append(f"The payment was {u['qty']} Xanax but this policy needs {pol['premium']}.")
    if not message_matches_policy(u["message"] or "", pol["policy_type"]) and (u["message"] or "") != pol["message"]:
        w.append(f"The payment message was {u['message'] or '(none)'} but this policy's code is {pol['message']}.")
    return w


def credit_options(conn, item_id, now):
    """What the owner can credit unmatched payment `item_id` to. Returns (data, error)."""
    u = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (item_id,)).fetchone()
    if u is None:
        return None, "Unmatched payment not found."
    if u["status"] != "open":
        return None, f"Unmatched payment #{item_id} is already '{u['status']}'."
    out = {"id": u["id"], "sender_id": u["sender_id"], "sender_name": u["sender_name"], "item": u["item"],
           "qty": u["qty"], "message": u["message"], "policies": [], "create": None, "create_unavailable": None}
    if (u["item"] or "").lower() != "xanax" or not u["qty"]:
        out["create_unavailable"] = "Only a Xanax payment with a known amount can be credited."
        return out, None
    for r in _credit_sender_policies(conn, u):
        problem = check_rules(conn, r["player_id"], r["policy_type"], now, exclude_id=r["id"])
        out["policies"].append({"policy_id": r["id"], "policy_type": r["policy_type"], "label": policy_display_name(r["policy_type"]),
                                "premium": r["premium"],
                                "status": status_of(r, now), "message": r["message"], "created_at": r["created_at"],
                                "warnings": _credit_warnings(u, r), "blocked": problem})
    ptype = MESSAGE_TO_TYPE.get(normalize_message(u["message"]))   # t392u: case-insensitive
    out["assign_types"] = []
    if u["sender_id"]:
        # Owner-chosen policy type (e.g. Xanax received with no message): every sellable type whose price list has this
        # amount, with the rule check. The owner confirms with the customer which policy they meant.
        for t in SELLABLE_TYPES:
            if u["qty"] in [pr for _, pr in premium_options(POLICIES[t])]:
                out["assign_types"].append({"policy_type": t, "label": policy_display_name(t), "premium": u["qty"],
                                            "blocked": check_rules(conn, u["sender_id"], t, now)})
    if not u["sender_id"]:
        out["create_unavailable"] = "The payment has no player ID, so a policy cannot be created from it."
    elif ptype is None:
        out["create_unavailable"] = "The payment message is not a current policy code, so no policy type can be chosen."
    elif u["qty"] not in [p for _, p in premium_options(POLICIES[ptype])]:
        allowed = ", ".join(str(p) for _, p in premium_options(POLICIES[ptype]))
        out["create_unavailable"] = f"{u['qty']} Xanax is not a {policy_display_name(ptype)} price (allowed: {allowed})."
    else:
        problem = check_rules(conn, u["sender_id"], ptype, now)
        if problem:
            out["create_unavailable"] = problem
        else:
            out["create"] = {
                "policy_type": ptype, "label": policy_display_name(ptype), "premium": u["qty"], "message": POLICIES[ptype]["message"],
                "warnings": ["Overdose X cannot be detected without the player's own key, so the policy is created "
                             "without it (Standard payouts). You can approve a claim with odx=on later.",
                             "Coverage starts now, when you credit it, not at the time of the payment."]}
    return out, None


def credit_unmatched(conn, item_id, now, policy_id=None, create=False, confirm=False, note=None, via="owner",
                     policy_type=None):
    """Credit an open unmatched payment to a pending/unpaid policy of the sender (policy_id) or to a new policy created
    from the payment (create=True). Call inside a transaction. Returns a dict: ok, message, policy_id, needs_confirm,
    warnings. Anything that does not fit the normal rules (amount/code differs, create-from-payment) needs confirm=True."""
    res = lambda ok, msg, **kw: {"ok": ok, "message": msg, "policy_id": None, "needs_confirm": False, "warnings": [], **kw}
    opts, error = credit_options(conn, item_id, now)
    if error:
        return res(False, error)
    u = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (item_id,)).fetchone()
    if create and policy_type:
        # Owner assigns the payment to a policy type they chose (after confirming with the customer).
        policy_type = str(policy_type).strip()
        ch = next((t for t in opts.get("assign_types", []) if t["policy_type"] == policy_type), None)
        if not u["sender_id"]:
            return res(False, "The payment has no player ID, so a policy cannot be created from it.")
        if policy_type not in SELLABLE_TYPES:
            return res(False, f"Unknown or retired policy type {policy_type!r}. Valid: {', '.join(SELLABLE_TYPES)}.")
        if ch is None:
            allowed = ", ".join(str(pr) for _, pr in premium_options(POLICIES[policy_type]))
            return res(False, f"{u['qty']} Xanax is not a {policy_display_name(policy_type)} price (allowed: {allowed}).")
        if ch["blocked"]:
            return res(False, f"A {ch['label']} policy cannot be created for this sender: {ch['blocked']}")
        c = {"policy_type": policy_type, "premium": u["qty"], "label": ch["label"],
             "warnings": [f"The payment message was {u['message'] or '(none)'}; assigned to {ch['label']} by the owner.",
                          "Overdose X cannot be detected without the player's own key, so the policy is created "
                          "without it (Standard payouts). You can approve a claim with odx=on later.",
                          "Coverage starts now, when you credit it, not at the time of the payment."]}
        if not confirm:
            return res(False, "Confirm to create a policy from this payment.", needs_confirm=True, warnings=c["warnings"])
        ptype, premium = c["policy_type"], c["premium"]
        cfg = POLICIES[ptype]
        name = (u["sender_name"] or "").strip()[:60] or f"Player {u['sender_id']}"
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
                                     max_claims, has_overdose_x, status, duration_hours, test_mode, faction_id, faction_name,
                                     odx_detected_at, loyalty_disabled, dose_cap, ecstasy_dose_cap, multiplier, tier_ladder, payout_version,
                                     odx_declared, odx_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'pending', ?, 0, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, 0, 'none')""",
            (u["sender_id"], name, ptype, cfg["message"], premium, premium, now, cfg["max_claims"], cfg["hours"],
             int(not cfg.get("loyalty", True)), int(cfg.get("dose_cap", 0)), int(cfg.get("ecstasy_dose_cap", 0)), _registered_multiplier(ptype, premium),
             STACKCAT_LADDER_CURRENT if ptype in PAYOUT_TIERS else None, PAYOUT_VERSION_CURRENT.get(ptype)))
        policy_id = cur.lastrowid
        warnings = c["warnings"]
    elif create:
        c = opts["create"]
        if c is None:
            return res(False, opts["create_unavailable"] or "A policy cannot be created from this payment.")
        if not confirm:
            return res(False, "Confirm to create a policy from this payment.", needs_confirm=True, warnings=c["warnings"])
        ptype, premium = c["policy_type"], c["premium"]
        cfg = POLICIES[ptype]
        name = (u["sender_name"] or "").strip()[:60] or f"Player {u['sender_id']}"
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
                                     max_claims, has_overdose_x, status, duration_hours, test_mode, faction_id, faction_name,
                                     odx_detected_at, loyalty_disabled, dose_cap, ecstasy_dose_cap, multiplier, tier_ladder, payout_version,
                                     odx_declared, odx_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'pending', ?, 0, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, 0, 'none')""",
            (u["sender_id"], name, ptype, cfg["message"], premium, premium, now, cfg["max_claims"], cfg["hours"],
             int(not cfg.get("loyalty", True)), int(cfg.get("dose_cap", 0)), int(cfg.get("ecstasy_dose_cap", 0)), _registered_multiplier(ptype, premium),
             STACKCAT_LADDER_CURRENT if ptype in PAYOUT_TIERS else None, PAYOUT_VERSION_CURRENT.get(ptype)))
        policy_id = cur.lastrowid
        warnings = c["warnings"]
    else:
        match = next((p for p in opts["policies"] if p["policy_id"] == to_int(policy_id)), None)
        if match is None:
            return res(False, f"Policy #{policy_id} is not a pending or unpaid policy of this sender.")
        if match["blocked"]:
            return res(False, f"Policy #{match['policy_id']} cannot be activated: {match['blocked']}")
        if match["warnings"] and not confirm:
            return res(False, "Confirm to credit despite: " + " ".join(match["warnings"]), needs_confirm=True,
                       warnings=match["warnings"])
        policy_id, warnings = match["policy_id"], match["warnings"]
    row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    ok, msg = activate(conn, row, now, now)
    if not ok:
        return res(False, f"Policy #{policy_id} was not activated: {msg}")
    text = f"Credited to policy #{policy_id}" + (" (created from this payment)" if create else "") \
        + (f" (assigned to {policy_type} by the owner)" if create and policy_type else "")
    extra = str(note or "").strip()[:200]
    conn.execute("UPDATE unmatched_payments SET status = 'credited', policy_id = ?, note = ?, resolved_at = ?, resolved_via = ? "
                 "WHERE id = ?", (policy_id, text + (f" - {extra}" if extra else ""), now, via, item_id))
    log.info("Unmatched payment %s credited to policy %s", item_id, policy_id)
    return res(True, f"Unmatched payment #{item_id} credited: policy #{policy_id} is now active.", policy_id=policy_id,
               warnings=warnings)


def credit_unmatched_and_snapshot(item_id, policy_id=None, create=False, confirm=False, note=None, via="owner",
                                  policy_type=None):
    """credit_unmatched in its own transaction, then the same activation baseline snapshot `confirm` takes."""
    conn = db()
    try:
        with conn:
            r = credit_unmatched(conn, item_id, int(time.time()), policy_id, create, confirm, note, via, policy_type)
    finally:
        conn.close()
    if r["ok"]:
        try:
            snapshot_after_activation([r["policy_id"]])
        except Exception:
            log.exception("Activation snapshot failed")
    return r


def _action_unmatched_dashboard(conn, item_id, new_status, note, now):
    return action_unmatched(conn, item_id, new_status, note, now, "dashboard")


def acknowledge_unmatched(conn, upto=None):
    """t247u: the owner has seen every unmatched payment up to `upto` (default: all so far). Server-side marker, shared by
    every browser; only an id, never anything about a key. Returns the new marker."""
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM unmatched_payments").fetchone()[0]
    seen = min(top, max(0, to_int(upto) if to_int(upto) is not None else top))
    cur = int(get_setting(conn, "unmatched_seen_id", "0") or 0)
    seen = max(cur, seen)   # never moves backwards
    conn.execute("INSERT INTO settings (key, value) VALUES ('unmatched_seen_id', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(seen),))
    return seen


def action_refund_policy(conn, policy_id, now):
    r = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    if r is None:
        return False, "Policy not found."
    if r["status"] != "rejected" or r["refund_status"]:
        return False, f"Policy #{policy_id} is not a rejected policy awaiting a refund."
    conn.execute("UPDATE policies SET refund_status = 'refunded', refunded_at = ? WHERE id = ?", (now, policy_id))
    return True, f"Policy #{policy_id} marked refunded ({r['premium']} Xanax)."


# ----------------------------------------------------------------------------- TCP&C Referral Partners (t172u)
# 2% recurring commission model. All amounts are INTEGER hundredths of a Xanax (1 Xanax = 100); never floats.
#  - Referring customer: 2 hundredths per qualifying premium Xanax (1 Xanax per 50), for 365 days from the referred
#    customer's first genuine paid policy activation. Fractions accumulate across all referred customers and carry forward.
#  - Referred customer: one-time 1 Xanax welcome reward once their completed qualifying premiums reach 50 Xanax.
#  - Qualifying policy ("completed / retained"): paid (paid_at set), not a test purchase, never refunded, status 'active'
#    or 'replaced' (so never rejected / unpaid / pending), and its coverage is over (end_time passed, which also covers a
#    reached dose cap; or all claims used; or replaced by a newer purchase). Claims do not disqualify it. It must have been
#    purchased (created) and activated (paid) on or before the referral's expires_at.
#  - Weekly job (background poller and `python app.py referral-payouts`): sweep, then turn each referrer's balance into
#    whole-Xanax queued payouts with unique txn ids. The owner sends the Xanax by hand in Torn and marks them paid.
#    The automatic run happens at/after Sunday 00:00 UTC (TCT), once per Sunday boundary (t175u).
import secrets as _secrets

REFERRAL_RATE_HUNDREDTHS_PER_XANAX = 2      # 2% of 1 Xanax = 2 hundredths
REFERRAL_DAYS = 365
REFERRAL_WELCOME_THRESHOLD_HUNDREDTHS = 5000  # 50 Xanax of completed qualifying premium
REFERRAL_WELCOME_XANAX = 1
REFERRAL_MIN_PAYOUT_XANAX = 1
REFERRAL_PILOT_DAYS = 90
REFERRAL_PAYOUT_INTERVAL = 7 * 86400        # (kept for reference; the schedule is now Sunday 00:00 UTC, see last_sunday_start)
REFERRAL_RETENTION_DAYS = 90
REFERRAL_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
REFERRAL_CODE_RE = re.compile(r"^[A-Z0-9]{4,16}$")
# Completed + retained (see the header comment). Params: now, now.
REFERRAL_COMPLETED_SQL = ("p.paid_at IS NOT NULL AND p.test_mode = 0 AND p.refund_status IS NULL "
                          "AND p.status IN ('active', 'expired', 'replaced') "
                          "AND (p.status = 'replaced' OR (p.end_time > 0 AND p.end_time <= ?) OR p.claims_used >= p.max_claims)")
REFERRAL_GENUINE_PAID_SQL = ("p.paid_at IS NOT NULL AND p.test_mode = 0 AND p.refund_status IS NULL "
                             "AND p.status IN ('active', 'expired', 'replaced')")


def init_referral_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS referral_codes (
            player_id  INTEGER PRIMARY KEY,
            code       TEXT NOT NULL UNIQUE,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS referrals (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            referring_id  INTEGER NOT NULL,
            referred_id   INTEGER NOT NULL UNIQUE,      -- one permanent referrer per referred customer
            code          TEXT NOT NULL,
            registered_at INTEGER NOT NULL,             -- when the verified key + link were recorded
            first_paid_at INTEGER,                      -- first genuine paid policy activation (clock start)
            expires_at    INTEGER,                      -- first_paid_at + 365 days
            status        TEXT NOT NULL DEFAULT 'registered'   -- registered / active / expired
        );
        CREATE INDEX IF NOT EXISTS idx_referrals_referring ON referrals(referring_id);
        -- commission ledger: one credit per policy, ever
        CREATE TABLE IF NOT EXISTS referral_commissions (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            referral_id       INTEGER NOT NULL REFERENCES referrals(id),
            referring_id      INTEGER NOT NULL,
            referred_id       INTEGER NOT NULL,
            policy_id         INTEGER NOT NULL UNIQUE,
            premium           INTEGER NOT NULL,         -- whole Xanax
            amount_hundredths INTEGER NOT NULL,
            status            TEXT NOT NULL DEFAULT 'credited',   -- credited / void
            created_at        INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_refcomm_referring ON referral_commissions(referring_id);
        CREATE INDEX IF NOT EXISTS idx_refcomm_referred ON referral_commissions(referred_id);
        -- reward payments (commission payouts and welcome rewards); every row has a unique transaction id
        CREATE TABLE IF NOT EXISTS referral_rewards (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_id       TEXT NOT NULL UNIQUE,
            kind         TEXT NOT NULL,                 -- commission / welcome
            player_id    INTEGER NOT NULL,
            amount_xanax INTEGER NOT NULL,
            status       TEXT NOT NULL DEFAULT 'queued', -- queued / paid / void
            created_at   INTEGER NOT NULL,
            paid_at      INTEGER,
            voided_at    INTEGER,
            note         TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_refrew_player ON referral_rewards(player_id);
        CREATE UNIQUE INDEX IF NOT EXISTS ux_refrew_welcome ON referral_rewards(player_id) WHERE kind = 'welcome';
    """)
    now = int(time.time())
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('referral_enrollment_open', '1')")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('referral_pilot_start', ?)", (str(now),))
    start = int(get_setting(conn, "referral_pilot_start", now))
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('referral_pilot_end', ?)",
                 (str(start + REFERRAL_PILOT_DAYS * 86400),))
    _add_columns(conn, "referral_rewards", [
        ("xanax_price_usd", "INTEGER"),
        ("usd_value", "INTEGER"),
        ("price_source", "TEXT"),
        ("price_recorded_at", "INTEGER"),
    ])
    backfill_referral_reward_prices(conn)


def backfill_referral_reward_prices(conn):
    """t457u: idempotent backfill of Xanax $ price on historical paid referral rewards lacking one. Never overwrites
    a recorded price; unpriced paid referral rewards get the configured price per Xanax ($870,000 default)."""
    now = int(time.time())
    rows = conn.execute(
        """SELECT id, amount_xanax, xanax_price_usd, usd_value
           FROM referral_rewards
           WHERE status = 'paid' AND (xanax_price_usd IS NULL OR usd_value IS NULL)""").fetchall()
    n = 0
    default_price = None
    for r in rows:
        amt = int(r["amount_xanax"] or 0)
        if r["xanax_price_usd"] is not None:
            conn.execute("UPDATE referral_rewards SET usd_value = ? WHERE id = ? AND usd_value IS NULL",
                         (amt * int(r["xanax_price_usd"]), r["id"]))
            n += 1
            continue
        if default_price is None:
            default_price = configured_xanax_price(conn)
        price = default_price
        conn.execute(
            """UPDATE referral_rewards SET xanax_price_usd = ?, usd_value = ?, price_source = 'backfill',
               price_recorded_at = ? WHERE id = ? AND xanax_price_usd IS NULL""",
            (price, amt * price, now, r["id"]))
        n += 1
    if n:
        log.info("Backfilled Xanax price on %d historical paid referral reward(s)", n)
    return n


def fmt_hundredths(h):
    h = int(h or 0)
    sign = "-" if h < 0 else ""
    h = abs(h)
    return f"{sign}{h // 100}.{h % 100:02d}"


def referral_settings(conn, now=None):
    now = int(now or time.time())
    start = int(get_setting(conn, "referral_pilot_start", now))
    end = int(get_setting(conn, "referral_pilot_end", start + REFERRAL_PILOT_DAYS * 86400))
    switch = get_setting(conn, "referral_enrollment_open", "1") != "0"
    return {"enrollment_switch": switch, "pilot_start": start, "pilot_end": end,
            "enrollment_open": switch and now < end, "pilot_over": now >= end,
            "last_payout_run": int(get_setting(conn, "referral_last_payout_run", 0) or 0) or None}


def set_referral_settings(conn, enrollment_open=None, pilot_end=None):
    if enrollment_open is not None:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('referral_enrollment_open', ?)",
                     ("1" if enrollment_open else "0",))
    if pilot_end is not None:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('referral_pilot_end', ?)", (str(int(pilot_end)),))


def _new_code(conn):
    for _ in range(50):
        code = "".join(_secrets.choice(REFERRAL_CODE_ALPHABET) for _ in range(8))
        if code.isdigit():       # t175u: an all-digit value is read as a player id by attribute_referral
            continue
        if not conn.execute("SELECT 1 FROM referral_codes WHERE code = ?", (code,)).fetchone():
            return code
    raise RuntimeError("could not allocate a referral code")


def _new_txn_id(conn, kind, now):
    prefix = "RC" if kind == "commission" else "RW"
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y%m%d")
    for _ in range(50):
        txn = f"{prefix}-{day}-{_secrets.token_hex(4).upper()}"
        if not conn.execute("SELECT 1 FROM referral_rewards WHERE txn_id = ?", (txn,)).fetchone():
            return txn
    raise RuntimeError("could not allocate a transaction id")


def has_genuine_paid_policy(conn, player_id):
    """Any real (non-test) policy that was ever paid for, refunded or not, rejected or not: an existing paying customer."""
    return conn.execute("SELECT 1 FROM policies p WHERE p.player_id = ? AND p.paid_at IS NOT NULL AND p.test_mode = 0 LIMIT 1",
                        (player_id,)).fetchone() is not None


def referral_code_for(conn, player_id, now, create=True):
    """The player's permanent referral code. Only existing customers (a genuine, retained paid policy) get one."""
    r = conn.execute("SELECT code FROM referral_codes WHERE player_id = ?", (player_id,)).fetchone()
    if r:
        return r["code"]
    if not create or player_id == OWNER_ID:
        return None
    if not conn.execute(f"SELECT 1 FROM policies p WHERE p.player_id = ? AND {REFERRAL_GENUINE_PAID_SQL} LIMIT 1",
                        (player_id,)).fetchone():
        return None
    code = _new_code(conn)
    conn.execute("INSERT INTO referral_codes (player_id, code, created_at) VALUES (?, ?, ?)", (player_id, code, now))
    notify_referral_code(conn, player_id, code)   # t303u: first creation only; sent after commit
    return code


REFERRAL_REJECT_MESSAGES = {
    "invalid_code": "That referral code is not valid.",
    "unknown_code": "That referral code does not exist.",
    "self_referral": "You cannot use your own referral link.",
    "already_referred": "You already have a referring customer; it cannot be changed.",
    "existing_customer": "Referral links are for new customers only; existing customers cannot be assigned a referrer.",
    "enrollment_paused": "New referral enrollment is currently paused.",
    "owner": "The owner account cannot take part in the referral program.",
}


def attribute_referral(conn, player_id, code, now):
    """Record a referral for a VERIFIED player id (from the key check). Returns (status, message):
    'recorded' or a rejection reason from REFERRAL_REJECT_MESSAGES. Call inside a transaction."""
    code = str(code or "").strip().upper()
    numeric = code.isascii() and code.isdigit() and len(code) <= 10     # t175u: a plain player id (the dashboard link is /?ref=<id>)
    if not numeric and not REFERRAL_CODE_RE.match(code):
        return "invalid_code", REFERRAL_REJECT_MESSAGES["invalid_code"]
    if player_id == OWNER_ID:
        return "owner", REFERRAL_REJECT_MESSAGES["owner"]
    owner = conn.execute("SELECT player_id FROM referral_codes WHERE code = ?", (code,)).fetchone()
    if owner is None and numeric:
        pid = int(code)
        # resolves only to an eligible referrer: a genuine, retained paid policy, never the owner
        if pid == player_id:
            return "self_referral", REFERRAL_REJECT_MESSAGES["self_referral"]
        if pid != OWNER_ID and conn.execute(f"SELECT 1 FROM policies p WHERE p.player_id = ? AND {REFERRAL_GENUINE_PAID_SQL} LIMIT 1",
                                            (pid,)).fetchone():
            owner = {"player_id": pid}
    if owner is None:
        return "unknown_code", REFERRAL_REJECT_MESSAGES["unknown_code"]
    referring = owner["player_id"]
    if referring == player_id:
        return "self_referral", REFERRAL_REJECT_MESSAGES["self_referral"]
    if conn.execute("SELECT 1 FROM referrals WHERE referred_id = ?", (player_id,)).fetchone():
        return "already_referred", REFERRAL_REJECT_MESSAGES["already_referred"]
    if has_genuine_paid_policy(conn, player_id):
        return "existing_customer", REFERRAL_REJECT_MESSAGES["existing_customer"]
    if not referral_settings(conn, now)["enrollment_open"]:
        return "enrollment_paused", REFERRAL_REJECT_MESSAGES["enrollment_paused"]
    try:
        conn.execute("INSERT INTO referrals (referring_id, referred_id, code, registered_at, status) VALUES (?, ?, ?, ?, 'registered')",
                     (referring, player_id, code, now))
    except sqlite3.IntegrityError:
        return "already_referred", REFERRAL_REJECT_MESSAGES["already_referred"]
    log.info("Referral recorded: %s referred by %s", player_id, referring)
    return "recorded", "Referral recorded. Welcome to TCP&C!"


def referral_sweep(conn, now):
    """Idempotent: start clocks, credit completed qualifying policies (once each), void credits whose policy was later
    refunded/rejected, and queue welcome rewards (once per referred customer). Returns counts. Call inside a transaction."""
    out = {"clocks": 0, "credits": 0, "voided": 0, "welcome": 0}
    for ref in conn.execute("SELECT * FROM referrals").fetchall():
        first, expires = ref["first_paid_at"], ref["expires_at"]
        if first is None:
            r = conn.execute(f"SELECT MIN(p.paid_at) AS t FROM policies p WHERE p.player_id = ? AND {REFERRAL_GENUINE_PAID_SQL}",
                             (ref["referred_id"],)).fetchone()
            if r and r["t"]:
                first, expires = int(r["t"]), int(r["t"]) + REFERRAL_DAYS * 86400
                conn.execute("UPDATE referrals SET first_paid_at = ?, expires_at = ?, status = 'active' WHERE id = ?",
                             (first, expires, ref["id"]))
                out["clocks"] += 1
        if first is None:
            continue
        status = "expired" if now > expires else "active"
        if status != ref["status"]:
            conn.execute("UPDATE referrals SET status = ? WHERE id = ?", (status, ref["id"]))
        rows = conn.execute(f"""SELECT p.id, p.premium FROM policies p
                                WHERE p.player_id = ? AND {REFERRAL_COMPLETED_SQL}
                                  AND p.created_at <= ? AND p.paid_at <= ?
                                  AND NOT EXISTS (SELECT 1 FROM referral_commissions rc WHERE rc.policy_id = p.id)""",
                            (ref["referred_id"], now, expires, expires)).fetchall()
        for p in rows:
            amount = int(p["premium"]) * REFERRAL_RATE_HUNDREDTHS_PER_XANAX
            cur = conn.execute("""INSERT OR IGNORE INTO referral_commissions (referral_id, referring_id, referred_id, policy_id,
                                      premium, amount_hundredths, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'credited', ?)""",
                               (ref["id"], ref["referring_id"], ref["referred_id"], p["id"], int(p["premium"]), amount, now))
            out["credits"] += cur.rowcount
        # a credited policy that was later refunded or rejected no longer qualifies
        cur = conn.execute("""UPDATE referral_commissions SET status = 'void'
                              WHERE referral_id = ? AND status = 'credited' AND policy_id IN (
                                  SELECT id FROM policies WHERE refund_status IS NOT NULL OR status NOT IN ('active', 'expired', 'replaced')
                                                             OR test_mode != 0)""", (ref["id"],))
        out["voided"] += cur.rowcount
        q = conn.execute("""SELECT COALESCE(SUM(premium), 0) AS s FROM referral_commissions
                            WHERE referred_id = ? AND status = 'credited'""", (ref["referred_id"],)).fetchone()["s"]
        if int(q) * 100 >= REFERRAL_WELCOME_THRESHOLD_HUNDREDTHS and not conn.execute(
                "SELECT 1 FROM referral_rewards WHERE player_id = ? AND kind = 'welcome'", (ref["referred_id"],)).fetchone():
            conn.execute("""INSERT OR IGNORE INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at, note)
                            VALUES (?, 'welcome', ?, ?, 'queued', ?, 'Welcome reward: 50 Xanax of completed policies')""",
                         (_new_txn_id(conn, "welcome", now), ref["referred_id"], REFERRAL_WELCOME_XANAX, now))
            out["welcome"] += 1
    return out


def referrer_balance(conn, player_id):
    """(credited_hundredths, paid_xanax, queued_xanax, carry_hundredths) for a referring customer. The carry is what has
    not been turned into a payout yet: credited - 100 * (queued + paid). Void payouts go back into the carry."""
    credited = conn.execute("""SELECT COALESCE(SUM(amount_hundredths), 0) AS s FROM referral_commissions
                               WHERE referring_id = ? AND status = 'credited'""", (player_id,)).fetchone()["s"]
    paid = conn.execute("""SELECT COALESCE(SUM(amount_xanax), 0) AS s FROM referral_rewards
                           WHERE player_id = ? AND kind = 'commission' AND status = 'paid'""", (player_id,)).fetchone()["s"]
    queued = conn.execute("""SELECT COALESCE(SUM(amount_xanax), 0) AS s FROM referral_rewards
                             WHERE player_id = ? AND kind = 'commission' AND status = 'queued'""", (player_id,)).fetchone()["s"]
    credited, paid, queued = int(credited), int(paid), int(queued)
    return credited, paid, queued, credited - 100 * (paid + queued)


def run_referral_payouts(conn, now):
    """Weekly payout job (also the owner's 'Run weekly payout now'). Idempotent: a second run right after the first
    queues nothing, because queued payouts already count against the balance. Returns the new payout rows."""
    referral_sweep(conn, now)
    made = []
    for r in conn.execute("SELECT DISTINCT referring_id FROM referral_commissions WHERE status = 'credited'").fetchall():
        pid = r["referring_id"]
        _, _, _, carry = referrer_balance(conn, pid)
        whole = carry // 100
        if whole >= REFERRAL_MIN_PAYOUT_XANAX:
            txn = _new_txn_id(conn, "commission", now)
            conn.execute("""INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at, note)
                            VALUES (?, 'commission', ?, ?, 'queued', ?, ?)""",
                         (txn, pid, int(whole), now, f"Weekly commission payout ({fmt_hundredths(whole * 100)} of {fmt_hundredths(carry)} Xanax)"))
            made.append({"txn_id": txn, "player_id": pid, "amount_xanax": int(whole)})
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('referral_last_payout_run', ?)", (str(now),))
    return made


def last_sunday_start(now):
    """Unix time of the most recent Sunday 00:00 UTC (TCT) at or before `now`. 1970-01-01 was a Thursday, so day % 7 == 3 is Sunday."""
    day = int(now) // 86400
    return (day - (day - 3) % 7) * 86400


def referral_tick(conn, now):
    """Background loop hook: sweep every cycle; run the payout job once at/after each Sunday 00:00 UTC (t175u).
    Idempotent: once a run (automatic or the owner's button / CLI) has happened since that Sunday boundary, nothing more runs
    until the next one; a missed Sunday is caught up at the next tick."""
    referral_sweep(conn, now)
    last = int(get_setting(conn, "referral_last_payout_run", 0) or 0)
    if last < last_sunday_start(now):
        return run_referral_payouts(conn, now)
    return []


def action_referral_reward(conn, reward_id, new_status, now):
    r = conn.execute("SELECT * FROM referral_rewards WHERE id = ?", (reward_id,)).fetchone()
    if r is None:
        return False, "Referral payout not found."
    if r["status"] != "queued":
        return False, f"Payout {r['txn_id']} is already {r['status']}."
    if new_status == "paid":
        price, price_source = claim_xanax_price(conn)
        amt = int(r["amount_xanax"] or 0)
        usd = amt * price if price is not None else None
        conn.execute(
            """UPDATE referral_rewards SET status = 'paid', paid_at = ?, xanax_price_usd = ?, usd_value = ?,
               price_source = ?, price_recorded_at = ? WHERE id = ?""",
            (now, price, usd, price_source if usd is not None else None, now if usd is not None else None, reward_id))
        return True, f"Payout {r['txn_id']} marked paid ({r['amount_xanax']} Xanax to [{r['player_id']}])."
    conn.execute("UPDATE referral_rewards SET status = 'void', voided_at = ? WHERE id = ?", (now, reward_id))
    extra = " The amount goes back into the referrer's balance." if r["kind"] == "commission" else " Welcome rewards are not re-issued."
    return True, f"Payout {r['txn_id']} voided.{extra}"


def referral_reconciliation(conn, now):
    """Owner-only, read-only referral payment reconciliation (t198u).
    Marking a payout paid is a manual owner action (action_referral_reward); the app records no outgoing Xanax transfer, so
    every paid row is listed as 'no transfer recorded' until transfer evidence exists. Also lists what is owed but unpaid
    (queued payouts, accrued carry below a whole Xanax) and ledger inconsistencies the data can show on its own."""
    names = _player_names(conn)
    paid = [dict(_reward_dict(r, names), evidence=None, evidence_status="no transfer recorded")
            for r in conn.execute("SELECT * FROM referral_rewards WHERE status = 'paid' ORDER BY paid_at, id")]
    queued = [dict(_reward_dict(r, names), age_days=round((now - int(r["created_at"])) / 86400, 1))
              for r in conn.execute("SELECT * FROM referral_rewards WHERE status = 'queued' ORDER BY created_at, id")]
    carry, issues = [], []
    for r in conn.execute("SELECT DISTINCT referring_id FROM referral_commissions").fetchall():
        pid = r["referring_id"]
        credited, p_x, q_x, c = referrer_balance(conn, pid)
        if c > 0:
            carry.append({"player_id": pid, "player_name": names.get(pid), "carry_hundredths": c, "carry": fmt_hundredths(c)})
        if c < 0:
            issues.append({"type": "commission_overpaid", "player_id": pid, "player_name": names.get(pid),
                           "detail": f"paid + queued {p_x + q_x} Xanax exceeds credited {fmt_hundredths(credited)} Xanax"})
    for r in conn.execute("""SELECT w.* FROM referral_rewards w LEFT JOIN referrals f ON f.referred_id = w.player_id
                             WHERE w.kind = 'welcome' AND w.status != 'void' AND (f.id IS NULL OR f.first_paid_at IS NULL)"""):
        issues.append({"type": "welcome_without_referral", "player_id": r["player_id"], "player_name": names.get(r["player_id"]),
                       "detail": f"welcome payout {r['txn_id']} ({r['status']}) has no referral with a paid first policy"})
    for r in conn.execute("SELECT * FROM referral_rewards WHERE status = 'paid' AND paid_at IS NULL"):
        issues.append({"type": "paid_without_date", "player_id": r["player_id"], "player_name": names.get(r["player_id"]),
                       "detail": f"payout {r['txn_id']} is marked paid with no paid date"})
    tot = lambda rows: sum(int(x["amount_xanax"]) for x in rows)
    return {"generated_at": now,
            "marked_paid_no_transfer": {"count": len(paid), "xanax": tot(paid), "items": paid},
            "owed_unpaid": {"queued_count": len(queued), "queued_xanax": tot(queued), "queued": queued,
                            "carry_hundredths": sum(x["carry_hundredths"] for x in carry), "carry": carry},
            "issues": issues,
            "evidence_source": None,
            "note": ("Paid status is set by the owner by hand; the app does not read the owner's outgoing item transfers, so it "
                     "cannot confirm any payout was sent. Matching needs the owner's sent-item records (for example Torn's "
                     "log of items sent, which needs a higher-access owner key than this app uses).")}


def _player_names(conn):
    return {r["player_id"]: r["player_name"] for r in conn.execute(
        "SELECT player_id, player_name FROM policies WHERE player_name IS NOT NULL ORDER BY id")}


def _reward_dict(r, names=None):
    keys = r.keys() if hasattr(r, "keys") else ()
    return {"id": r["id"], "txn_id": r["txn_id"], "kind": r["kind"], "player_id": r["player_id"],
            "player_name": (names or {}).get(r["player_id"]), "amount_xanax": r["amount_xanax"], "status": r["status"],
            "created_at": r["created_at"], "paid_at": r["paid_at"], "voided_at": r["voided_at"], "note": r["note"],
            "xanax_price_usd": r["xanax_price_usd"] if "xanax_price_usd" in keys else None,
            "usd_value": r["usd_value"] if "usd_value" in keys else None,
            "price_source": r["price_source"] if "price_source" in keys else None,
            "price_recorded_at": r["price_recorded_at"] if "price_recorded_at" in keys else None}


def customer_referral_info(conn, player_id, now):
    """Customer-facing data for ONE verified player: only their own numbers (never other players' data)."""
    st = referral_settings(conn, now)
    code = referral_code_for(conn, player_id, now, create=True)
    credited, paid, queued, carry = referrer_balance(conn, player_id)
    refs = conn.execute("SELECT status FROM referrals WHERE referring_id = ?", (player_id,)).fetchall()
    mine = conn.execute("SELECT * FROM referrals WHERE referred_id = ?", (player_id,)).fetchone()
    welcome = None
    if mine:
        q = int(conn.execute("SELECT COALESCE(SUM(premium), 0) AS s FROM referral_commissions WHERE referred_id = ? AND status = 'credited'",
                             (player_id,)).fetchone()["s"])
        w = conn.execute("SELECT * FROM referral_rewards WHERE player_id = ? AND kind = 'welcome'", (player_id,)).fetchone()
        welcome = {"status": w["status"] if w else "in_progress", "txn_id": w["txn_id"] if w else None,
                   "qualifying_premium": q, "threshold_xanax": REFERRAL_WELCOME_THRESHOLD_HUNDREDTHS // 100,
                   "reward_xanax": REFERRAL_WELCOME_XANAX}
    rewards = [_reward_dict(r) for r in conn.execute(
        "SELECT * FROM referral_rewards WHERE player_id = ? ORDER BY id DESC LIMIT 100", (player_id,))]
    for r in rewards:
        r.pop("player_name", None)
    return {"success": True, "code": code, "eligible": code is not None,
            "enrollment_open": st["enrollment_open"], "pilot_end": st["pilot_end"],
            "referral_count": len(refs), "active_referrals": sum(1 for r in refs if r["status"] == "active"),
            "accrued_hundredths": credited, "accrued": fmt_hundredths(credited),
            "unpaid_hundredths": credited - 100 * paid, "unpaid": fmt_hundredths(credited - 100 * paid),
            "queued_xanax": queued, "carry_hundredths": carry, "carry": fmt_hundredths(carry),
            "paid_xanax": paid, "referred": bool(mine), "welcome": welcome, "payouts": rewards,
            "program": {"rate_percent": 2, "xanax_per_commission": 50, "days": REFERRAL_DAYS,
                        "welcome_threshold_xanax": REFERRAL_WELCOME_THRESHOLD_HUNDREDTHS // 100,
                        "welcome_xanax": REFERRAL_WELCOME_XANAX, "min_payout_xanax": REFERRAL_MIN_PAYOUT_XANAX}}


def referral_dashboard_data(conn, player_id, now):
    """t175u: the exact JSON the customer dashboard component renders, for ONE verified player and nothing else (no other
    player's id or name, no owner data). Amounts are integers: premiums in whole Xanax, commissions in hundredths."""
    refs = conn.execute("SELECT first_paid_at, expires_at FROM referrals WHERE referring_id = ?", (player_id,)).fetchall()
    active = sum(1 for r in refs if r["first_paid_at"] is None or (r["expires_at"] is not None and now <= r["expires_at"]))
    c = conn.execute("""SELECT COALESCE(SUM(premium), 0) AS q, COALESCE(SUM(amount_hundredths), 0) AS a FROM referral_commissions
                        WHERE referring_id = ? AND status = 'credited'""", (player_id,)).fetchone()
    paid = int(conn.execute("""SELECT COALESCE(SUM(amount_xanax), 0) AS s FROM referral_rewards
                               WHERE player_id = ? AND kind = 'commission' AND status = 'paid'""", (player_id,)).fetchone()["s"])
    mine = conn.execute("SELECT id FROM referrals WHERE referred_id = ?", (player_id,)).fetchone()
    q_own = int(conn.execute("SELECT COALESCE(SUM(premium), 0) AS s FROM referral_commissions WHERE referred_id = ? AND status = 'credited'",
                             (player_id,)).fetchone()["s"]) if mine else 0
    w = conn.execute("SELECT status FROM referral_rewards WHERE player_id = ? AND kind = 'welcome'", (player_id,)).fetchone() if mine else None
    return {"playerId": str(player_id),
            "referringCustomer": {"totalReferredCustomers": len(refs), "activeReferredCustomers": active,
                                  "commissionRatePercent": 2, "qualifyingPremiums": int(c["q"]),
                                  "lifetimeCommissionHundredths": int(c["a"]), "paidCommissionHundredths": paid * 100},
            "referredCustomer": {"eligible": bool(mine), "qualifyingPremiums": q_own,
                                 "welcomeThreshold": REFERRAL_WELCOME_THRESHOLD_HUNDREDTHS // 100,
                                 "welcomeReward": REFERRAL_WELCOME_XANAX, "rewardPaid": bool(w and w["status"] == "paid")}}


def referral_report(conn, now):
    """Owner-only referral reporting. Test purchases are excluded everywhere."""
    st = referral_settings(conn, now)
    names = _player_names(conn)
    rows = []
    for ref in conn.execute("SELECT * FROM referrals ORDER BY id DESC").fetchall():
        rid = ref["referred_id"]
        comm = conn.execute("""SELECT COALESCE(SUM(premium), 0) AS q, COALESCE(SUM(amount_hundredths), 0) AS a, COUNT(*) AS n
                               FROM referral_commissions WHERE referral_id = ? AND status = 'credited'""", (ref["id"],)).fetchone()
        sold = conn.execute(f"SELECT COALESCE(SUM(p.premium), 0) AS s, COUNT(*) AS n FROM policies p WHERE p.player_id = ? AND {SOLD_POLICY_SQL}",
                            (rid,)).fetchone()
        cl = conn.execute("""SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN c.status = 'paid' THEN c.payout ELSE 0 END), 0) AS paid
                             FROM claims c JOIN policies p ON p.id = c.policy_id
                             WHERE c.player_id = ? AND p.test_mode = 0 AND c.status != 'rejected'""", (rid,)).fetchone()
        w = conn.execute("SELECT * FROM referral_rewards WHERE player_id = ? AND kind = 'welcome'", (rid,)).fetchone()
        welcome_cost = (w["amount_xanax"] * 100) if (w and w["status"] != "void") else 0
        net = int(sold["s"]) * 100 - int(cl["paid"]) * 100 - int(comm["a"]) - welcome_cost
        status = ref["status"]
        if ref["expires_at"] and now > ref["expires_at"]:
            status = "expired"
        rows.append({"id": ref["id"], "referring_id": ref["referring_id"], "referring_name": names.get(ref["referring_id"]),
                     "referred_id": rid, "referred_name": names.get(rid), "code": ref["code"], "status": status,
                     "registered_at": ref["registered_at"], "first_paid_at": ref["first_paid_at"], "expires_at": ref["expires_at"],
                     "qualifying_premium": int(comm["q"]), "commission_hundredths": int(comm["a"]),
                     "commission": fmt_hundredths(comm["a"]), "credited_policies": int(comm["n"]),
                     "premium_total": int(sold["s"]), "policies_sold": int(sold["n"]),
                     "claims": int(cl["n"]), "claims_paid_xanax": int(cl["paid"]),
                     "welcome_status": (w["status"] if w else ("in_progress" if ref["first_paid_at"] else "not_started")),
                     "welcome_txn": w["txn_id"] if w else None,
                     "net_profit_hundredths": net, "net_profit": fmt_hundredths(net)})
    referrers = []
    for r in conn.execute("SELECT DISTINCT referring_id FROM referrals").fetchall():
        credited, paid, queued, carry = referrer_balance(conn, r["referring_id"])
        referrers.append({"player_id": r["referring_id"], "player_name": names.get(r["referring_id"]),
                          "referrals": conn.execute("SELECT COUNT(*) AS n FROM referrals WHERE referring_id = ?", (r["referring_id"],)).fetchone()["n"],
                          "accrued_hundredths": credited, "accrued": fmt_hundredths(credited), "paid_xanax": paid,
                          "queued_xanax": queued, "carry_hundredths": carry, "carry": fmt_hundredths(carry)})
    # customers = players with at least one sold (genuine) policy; the owner's own test rows are excluded by SOLD_POLICY_SQL
    firsts = {r["player_id"]: r["t"] for r in conn.execute(
        f"SELECT p.player_id, MIN(p.paid_at) AS t FROM policies p WHERE {SOLD_POLICY_SQL} AND p.player_id != ? GROUP BY p.player_id", (OWNER_ID,))}
    referred_ids = {r["referred_id"] for r in conn.execute("SELECT referred_id FROM referrals WHERE first_paid_at IS NOT NULL")}
    referred_customers = len([p for p in firsts if p in referred_ids])
    organic_customers = len(firsts) - referred_customers
    new_since = [p for p, t in firsts.items() if t and t >= st["pilot_start"]]
    new_referred = len([p for p in new_since if p in referred_ids])
    # rewards cost (hundredths): credited commissions + non-void welcome rewards
    comm_total = int(conn.execute("SELECT COALESCE(SUM(amount_hundredths), 0) AS s FROM referral_commissions WHERE status = 'credited'").fetchone()["s"])
    welcome_total = 100 * int(conn.execute("SELECT COALESCE(SUM(amount_xanax), 0) AS s FROM referral_rewards WHERE kind = 'welcome' AND status != 'void'").fetchone()["s"])
    rewards_total = comm_total + welcome_total
    # post-referral underwriting: referred customers' sold premiums vs paid claims on those policies (whole Xanax)
    prem = sum(r["premium_total"] for r in rows if r["first_paid_at"])
    losses = sum(r["claims_paid_xanax"] for r in rows if r["first_paid_at"])
    # 90-day retention: referred customers who bought (and paid for) another policy within 90 days of their first one;
    # denominator = those whose 90-day window has ended, plus any already retained earlier.
    retained, eligible = 0, 0
    for ref in conn.execute("SELECT referred_id, first_paid_at FROM referrals WHERE first_paid_at IS NOT NULL").fetchall():
        again = conn.execute(f"""SELECT 1 FROM policies p WHERE p.player_id = ? AND {REFERRAL_GENUINE_PAID_SQL}
                                 AND p.paid_at > ? AND p.paid_at <= ? LIMIT 1""",
                             (ref["referred_id"], ref["first_paid_at"], ref["first_paid_at"] + REFERRAL_RETENTION_DAYS * 86400)).fetchone()
        if again:
            retained += 1; eligible += 1
        elif now >= ref["first_paid_at"] + REFERRAL_RETENTION_DAYS * 86400:
            eligible += 1
    dup_policy = conn.execute("SELECT COUNT(*) AS n FROM (SELECT policy_id FROM referral_commissions GROUP BY policy_id HAVING COUNT(*) > 1)").fetchone()["n"]
    dup_welcome = conn.execute("SELECT COUNT(*) AS n FROM (SELECT player_id FROM referral_rewards WHERE kind = 'welcome' GROUP BY player_id HAVING COUNT(*) > 1)").fetchone()["n"]
    dup_txn = conn.execute("SELECT COUNT(*) AS n FROM (SELECT txn_id FROM referral_rewards GROUP BY txn_id HAVING COUNT(*) > 1)").fetchone()["n"]
    queue = [_reward_dict(r, names) for r in conn.execute(
        "SELECT * FROM referral_rewards ORDER BY CASE status WHEN 'queued' THEN 0 ELSE 1 END, id DESC LIMIT 300")]
    pct = lambda n, d: (round(100.0 * n / d, 1) if d else None)
    return {"settings": st, "referrals": rows, "referrers": referrers, "payouts": queue,
            "metrics": {
                "referred_customers": referred_customers, "organic_customers": organic_customers,
                "registered_referrals": len(rows),
                "rewards_total_hundredths": rewards_total, "rewards_total": fmt_hundredths(rewards_total),
                "commission_total": fmt_hundredths(comm_total), "welcome_total": fmt_hundredths(welcome_total),
                "acquisition_cost_hundredths": (rewards_total // referred_customers) if referred_customers else None,
                "acquisition_cost": fmt_hundredths(rewards_total // referred_customers) if referred_customers else None,
                "referred_premium_xanax": prem, "referred_claims_paid_xanax": losses,
                "underwriting_margin_pct": pct(prem - losses, prem),
                "margin_after_rewards_pct": pct(prem * 100 - losses * 100 - rewards_total, prem * 100),
                "retention_90d_retained": retained, "retention_90d_eligible": eligible,
                "retention_90d_pct": pct(retained, eligible),
                "new_customers_since_pilot": len(new_since), "new_referred_customers": new_referred,
                "referred_share_pct": pct(new_referred, len(new_since)),
                "duplicate_rewards": int(dup_policy) + int(dup_welcome) + int(dup_txn),
                "queued_payouts": sum(1 for q in queue if q["status"] == "queued"),
                "queued_xanax": sum(q["amount_xanax"] for q in queue if q["status"] == "queued")}}


def cli_referral(args):
    """python app.py referral-payouts | referral-report"""
    now = int(time.time())
    conn = db()
    try:
        with conn:
            if args[0] == "referral-payouts":
                made = run_referral_payouts(conn, now)
                for m in made:
                    print(f"{m['txn_id']}  [{m['player_id']}]  {m['amount_xanax']} Xanax  queued")
                q = conn.execute("SELECT * FROM referral_rewards WHERE status = 'queued' ORDER BY id").fetchall()
                print(f"New payouts: {len(made)}. Queued payouts to send by hand in Torn: {len(q)}")
                for r in q:
                    print(f"  {r['txn_id']}  {r['kind']:<10} [{r['player_id']}]  {r['amount_xanax']} Xanax")
            else:
                rep = referral_report(conn, now)
                print(json.dumps(rep["metrics"], indent=2))
    finally:
        conn.close()
    return 0


# ----------------------------------------------------------------------------- HTTP helpers
def err(message, status=400):
    return jsonify({"error": message}), status


def parse_bool(v):
    """Strict boolean from a JSON body value: True / 1 / "true" / "1" / "yes" / "on" are true; anything else is false."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v == 1
    return isinstance(v, str) and v.strip().lower() in ("true", "1", "yes", "on")


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _admin_session_gen():
    """t327u: owner session generation. Logging out bumps it, which invalidates every owner token issued before."""
    try:
        conn = db()
        try:
            return str(get_setting(conn, "admin_session_gen", "0") or "0")
        finally:
            conn.close()
    except sqlite3.Error:
        return "0"


def _admin_sig(pid, exp, gen):
    return hmac.new(_ADMIN_SECRET, f"{pid}.{exp}.{gen}".encode(), hashlib.sha256).hexdigest()


def make_admin_token(player_id, now=None):
    exp = int(now or time.time()) + ADMIN_TOKEN_TTL
    msg = f"{player_id}.{exp}"
    sig = _admin_sig(player_id, exp, _admin_session_gen())
    return f"{msg}.{sig}", exp


def verify_admin_token(token):
    try:
        pid, exp, sig = str(token).split(".")
        if int(exp) <= time.time() or int(pid) != OWNER_ID:
            return None
        good = _admin_sig(pid, exp, _admin_session_gen())
        if hmac.compare_digest(sig, good):
            return int(pid)
    except (ValueError, TypeError):
        pass
    return None


def bump_admin_session_gen(conn):
    """t327u: log out every owner session (all browsers)."""
    gen = int(get_setting(conn, "admin_session_gen", "0") or 0) + 1
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('admin_session_gen', ?)", (str(gen),))
    return gen


def require_owner():
    """Owner check for admin routes: a signed session token (Authorization: Bearer ...), or the owner's
    Torn key in the JSON body (verified with Torn, never stored). Returns None if OK, else an error response."""
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""   # t338: Bearer only (X-Admin-Token retired)
    if token:
        if verify_admin_token(token):
            return None
        return err("Owner session expired. Validate your API key again.", 401)
    data = json_body() or {}
    if not data.get("api_key"):
        return err("Owner authentication required.", 401)
    blocked = owner_auth_blocked()
    if blocked:
        return blocked
    try:
        ku = torn_user(data.get("api_key"))
        player_id = ku[0]
    except TornError as e:
        if isinstance(e, KeyAccessError):
            g.key_access_error = e
        if torn_error_status(e) < 500:
            record_owner_auth_failure()
        return err(str(e), torn_error_status(e))
    if player_id != OWNER_ID:
        record_owner_auth_failure()
        return err("Only the owner can do this.", 403)
    if user_access(ku)[0] == "public":  # t222u: customers may use Public keys, owner access may not
        record_owner_auth_failure()
        g.key_access_error = KeyAccessError(OWNER_PUBLIC_KEY_MESSAGE, 403)  # keeps the message (route wrappers only reword plain 403s)
        return err(OWNER_PUBLIC_KEY_MESSAGE, 403)
    return None


# ---- t203u: abuse limits ------------------------------------------------------------------------------------------
# Every endpoint that takes a Torn API key makes Torn calls, and /api/register and /api/claim/manual also spend the
# shared 30/minute OWNER key budget (purchase snapshot, fresh counters). Without a limit one client could exhaust that
# budget (delaying payment and overdose detection for everyone), fill the database with pending rows, or use the
# server as a key-checking oracle. This is a small in-memory sliding-window limiter (single worker, no dependency).
# The limits are deliberately generous: a normal visitor makes a handful of these requests per minute (the page polls
# history once a minute). Requests carrying a valid owner session token are never limited. RATE_LIMIT=0 disables it.
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT", "1").strip() != "0"
RATE_LIMIT_MESSAGE = "Too many requests. Please wait a minute and try again."
# bucket -> (max requests, window seconds), counted per client IP
RATE_LIMITS = {
    "testimonial": (10, 60), # t340u: /api/testimonials/submit
    "coverage": (20, 60),    # t423u: public coverage lookup by Torn ID
    "auth": (30, 60),        # /api/validate-key, /api/admin/login, /api/referral/me, /api/referral/dashboard
    "player": (120, 60),     # /api/history, /api/loyalty (key verified with Torn on every call)
    "register": (20, 60),    # /api/register
    "claim": (20, 60),       # /api/claim/manual
    "admin": (30, 60),       # t327u: every other /api/admin/* request without a valid owner session token
}
# t327u: failed owner authentications (wrong / non-owner / Public key on /api/admin/*), counted across ALL client
# addresses. There is only one owner, so more than this many failures in the window blocks key-based owner
# authentication for everyone until the window passes. A valid owner session token is never blocked.
OWNER_AUTH_FAIL_LIMIT = (20, 600)
# bucket -> (max, window), counted per VERIFIED player id (after the key check, before any owner-key Torn call)
PLAYER_RATE_LIMITS = {
    "testimonial": (5, 3600),   # t340u
    "register": (10, 600),
    "claim": (10, 600),
}
RATE_LIMIT_PATHS = (
    ("/api/validate-key", "auth"), ("/api/admin/login", "auth"),
    ("/api/referral/me", "auth"), ("/api/referral/dashboard", "auth"),
    ("/api/history", "player"), ("/api/loyalty", "player"), ("/api/loyalty/progress", "player"),
    ("/api/register", "register"), ("/api/claim/manual", "claim"),
    ("/api/testimonials/submit", "testimonial"),
    ("/api/coverage", "coverage"),
)


class SlidingWindowLimiter:
    """Thread-safe in-memory limiter: at most `limit` hits per `window` seconds for each key."""
    MAX_KEYS = 20000

    def __init__(self):
        self._hits = {}
        self._lock = threading.Lock()

    def hit(self, key, limit, window, now=None):
        """Record a hit for key if allowed. Returns 0 if allowed, else seconds until the next hit is allowed."""
        now = time.time() if now is None else now
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= self.MAX_KEYS:
                    self._prune(now)
                q = self._hits[key] = collections.deque()
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(q[0] + window - now + 0.999))
            q.append(now)
            return 0

    def _prune(self, now):
        longest = max([w for _, w in RATE_LIMITS.values()] + [w for _, w in PLAYER_RATE_LIMITS.values()] + [60])
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - longest]:
            del self._hits[k]

    def reset(self):
        with self._lock:
            self._hits.clear()


RATE_LIMITER = SlidingWindowLimiter()
_owner_auth_failures = collections.deque()
_owner_auth_lock = threading.Lock()


def record_owner_auth_failure(now=None):
    if not RATE_LIMIT_ENABLED:
        return
    now = time.time() if now is None else now
    with _owner_auth_lock:
        _owner_auth_failures.append(now)
        while len(_owner_auth_failures) > OWNER_AUTH_FAIL_LIMIT[0] * 4:
            _owner_auth_failures.popleft()
    log.warning("Failed owner authentication from %s", client_ip() if has_request_context() else "?")


def owner_auth_blocked(now=None):
    """429 response while the global failed-owner-auth cap is reached, else None."""
    if not RATE_LIMIT_ENABLED:
        return None
    now = time.time() if now is None else now
    limit, window = OWNER_AUTH_FAIL_LIMIT
    with _owner_auth_lock:
        while _owner_auth_failures and _owner_auth_failures[0] <= now - window:
            _owner_auth_failures.popleft()
        if len(_owner_auth_failures) >= limit:
            wait = max(1, int(_owner_auth_failures[0] + window - now + 0.999))
        else:
            return None
    log.warning("Owner authentication temporarily blocked: too many failed attempts")
    return _too_many(wait), 429   # (response, status) like err(): route wrappers read problem[1]


def client_ip():
    """Client address. t327u: ProxyFix (TRUSTED_PROXIES) has already put the proxy-reported client address in
    remote_addr; a client-supplied X-Forwarded-For entry is not trusted."""
    return (request.remote_addr or "?")[:64]


def _too_many(retry_after):
    resp = jsonify({"error": RATE_LIMIT_MESSAGE})
    resp.status_code = 429
    resp.headers["Retry-After"] = str(int(retry_after))
    return resp


def rate_limit_player(bucket, player_id):
    """Per-verified-player limit. Returns a 429 response, or None if allowed."""
    if not RATE_LIMIT_ENABLED or bucket not in PLAYER_RATE_LIMITS or player_id == OWNER_ID:
        return None
    limit, window = PLAYER_RATE_LIMITS[bucket]
    wait = RATE_LIMITER.hit(("player", bucket, int(player_id)), limit, window)
    return _too_many(wait) if wait else None


def _has_owner_token():
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""   # t338: Bearer only (X-Admin-Token retired)
    return bool(token) and verify_admin_token(token) is not None


@app.before_request
def _rate_limit():
    if not RATE_LIMIT_ENABLED or request.method == "OPTIONS":
        return None
    path = request.path
    bucket = next((b for prefix, b in RATE_LIMIT_PATHS if path == prefix or path.startswith(prefix + "/")), None)
    if bucket is None and path.startswith("/api/admin/"):
        bucket = "admin"   # t327u: owner routes without a valid session token are limited too (key-guessing oracle)
    if bucket is None or _has_owner_token():
        return None
    limit, window = RATE_LIMITS[bucket]
    wait = RATE_LIMITER.hit(("ip", bucket, client_ip()), limit, window)
    if wait:
        log.warning("Rate limit hit: %s from %s", bucket, client_ip())
        return _too_many(wait)
    return None


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    # t327u: security headers on every response. Strict CSP: the page has no inline scripts, inline event handlers or
    # inline styles, and loads nothing from other sites (Google Tag Manager and the Tailwind CDN were removed).
    resp.headers["Content-Security-Policy"] = content_security_policy()
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Permissions-Policy"] = PERMISSIONS_POLICY
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if request.is_secure:   # HTTPS only (Railway's proxy says so in X-Forwarded-Proto; see TRUSTED_PROXIES)
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.path.startswith("/api/") and resp.headers.get("Cache-Control") != "no-store":
        resp.headers["Cache-Control"] = "no-store"   # t400u: owner/customer API data is never cached
    return resp


PERMISSIONS_POLICY = ("accelerometer=(), autoplay=(), camera=(), display-capture=(), encrypted-media=(), fullscreen=(), "
                      "geolocation=(), gyroscope=(), magnetometer=(), microphone=(), midi=(), payment=(), "
                      "picture-in-picture=(), publickey-credentials-get=(), screen-wake-lock=(), usb=(), "
                      "xr-spatial-tracking=(), interest-cohort=()")
# Where the page's fetch() may go: its own address, plus the owner "API address" presets (Railway / Chromebook).
CSP_CONNECT_EXTRA = ("https://od-insurance-production.up.railway.app", "http://localhost:5000", "http://127.0.0.1:5000")


def content_security_policy():
    connect = ["'self'", *CSP_CONNECT_EXTRA]
    m = re.match(r"^(https?://[^/\s\"'<>;,]+)", public_api_base())
    if m and m.group(1) not in connect:
        connect.append(m.group(1))   # PUBLIC_API_BASE (config.js), if set
    return ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
            f"connect-src {' '.join(connect)}; object-src 'none'; base-uri 'self'; form-action 'self'; "
            "frame-src 'none'; frame-ancestors 'none'; worker-src 'none'; manifest-src 'self'")


@app.errorhandler(404)
def not_found(_e):
    return err("Not found", 404)


@app.errorhandler(405)
def bad_method(_e):
    return err("Method not allowed", 405)


@app.errorhandler(413)
def too_large(_e):
    return err("Request body too large.", 413)


@app.errorhandler(500)
def server_error(_e):
    return err("Internal server error", 500)


# ----------------------------------------------------------------------------- routes
@app.get("/")
def index():
    return count_visitor(send_from_directory(BASE_DIR, "index.html"))   # t341u: server-side visitor count


def public_api_base():
    v = os.environ.get("PUBLIC_API_BASE", "").strip().rstrip("/")
    return v if re.match(r"^https?://[^\s\"'<>]+$", v) else ""


@app.get("/config.js")
def config_js():
    """Optional API_BASE override for the page (env PUBLIC_API_BASE). Empty = same origin as the page."""
    simple = True
    try:   # t345u
        conn = db()
        try:
            simple = bool(daily_setting(conn, "simple_mode"))
        finally:
            conn.close()
    except Exception:
        simple = True
    body = "window.OD_CONFIG = " + json.dumps({"apiBase": public_api_base(), "simpleMode": simple}) + ";\n"
    if simple:   # t345u: class on <html> so the simple page is drawn without first showing the full one
        body += "document.documentElement.classList.add(\"od-simple\");\n"
    return Response(body, mimetype="application/javascript", headers={"Cache-Control": "no-store"})


@app.get("/static/<name>")
def static_file(name):
    """t327u: the page's own script and stylesheets (an allowlist; nothing else in the folder is served)."""
    if name not in STATIC_FILES:
        return err("Not found", 404)
    resp = send_from_directory(STATIC_DIR, name, mimetype=STATIC_FILES[name], max_age=0)
    resp.headers["Cache-Control"] = "no-cache"   # revalidate (ETag) so a deploy never mixes old and new files
    return resp


@app.get("/favicon.ico")
def favicon():
    """t338: browsers ask for /favicon.ico on their own; answer with the page icon (same file as static/favicon.svg)."""
    resp = send_from_directory(STATIC_DIR, "favicon.svg", mimetype="image/svg+xml", max_age=0)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.get("/healthz")
def healthz():
    """t327u: health only. Owner key and poller details are not public (the owner dashboard shows them)."""
    try:
        conn = db()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        ok = True
    except sqlite3.Error:
        ok = False
    return jsonify({"ok": ok, "status": "ok" if ok else "error"}), (200 if ok else 503)


@app.get("/api/status")
def sales_status():
    conn = db()
    sales_open, message = get_sales(conn)
    conn.close()
    return jsonify({"sales_open": sales_open, "message": "" if sales_open else message})


NOTIFY_TEST_LIMIT = (5, 60)      # t295u: at most 5 test messages per minute
_notify_test_hits = []
NOTIFY_TEST_TEXT = "OD Insurance test notification: Discord alerts are working."


def _owner_problem():
    problem = require_owner()  # key is never stored or logged
    if problem and problem[1] == 403 and not isinstance(getattr(g, "key_access_error", None), KeyAccessError):
        return err("Only the owner can change Discord alerts.", 403)
    return problem


def change_notify_switch(on, via):
    """t295u: set the master switch. Turning OFF posts 'turned OFF' first; turning ON posts 'turned ON' after.
    Returns (changed, notice) where notice is the result of the on/off message (None if unchanged/not configured)."""
    conn = db()
    try:
        was = notify_switch_on(conn)
        url = discord_webhook()[0]
        notice = None
        if was == on:
            return False, None
        text = f"Discord alerts turned {'ON' if on else 'OFF'} from the {via}."
        if not on:
            if url:
                notice = _discord_post(url, text)   # before disabling
            with conn:
                set_notify_switch(conn, False)
        else:
            with conn:
                set_notify_switch(conn, True)
            if url:
                notice = _discord_post(url, text)
        log.info("Discord alerts turned %s from the %s", "ON" if on else "OFF", via)
        return True, notice
    finally:
        conn.close()


@app.route("/api/admin/notify", methods=["GET", "POST"])
def admin_notify():
    """t295u: owner-only Discord alerts switch. GET: state. POST {enabled: bool}: turn alerts on/off."""
    problem = _owner_problem()   # t338: owner check first, then the body
    if problem:
        return problem
    data = json_body() if request.method == "POST" else {}
    if request.method == "POST":
        if data is None:
            return err("Request body must be JSON.")
        if not isinstance(data.get("enabled"), bool):
            return err("enabled must be true or false.")
    out = {"success": True}
    if request.method == "POST":
        changed, notice = change_notify_switch(data["enabled"], "dashboard")
        out["changed"] = changed
        if notice is not None:
            out["notice_sent"] = bool(notice[0])
    out.update(notify_state())
    return jsonify(out)


@app.post("/api/admin/notify/test")
def admin_notify_test():
    """t295u: owner-only test message, sent synchronously (5s timeout), even when the alerts switch is OFF."""
    problem = _owner_problem()
    if problem:
        return problem
    url, source = discord_webhook()
    if not url:
        log.warning("Discord test message not sent: webhook %s", "invalid (not a Discord webhook URL)" if source == "invalid" else "not configured")
        if source == "invalid":
            msg = ("Not sent: the Discord webhook set on this server is not a Discord webhook URL (" + (webhook_problem() or "format problem")
                   + "). In Railway → od-insurance service → Variables, check DISCORD_WEBHOOK_URL, then apply/deploy.")
        else:
            msg = ("Not sent: no Discord webhook is set on this server. In Railway → od-insurance service → Variables, "
                   "add DISCORD_WEBHOOK_URL, then apply/deploy.")
        return jsonify({"success": False, "result": "not_configured", "webhook_status": "invalid" if source == "invalid" else "not_set",
                        "message": msg}), 200
    now = time.time()
    with _notify_lock:
        _notify_test_hits[:] = [t for t in _notify_test_hits if now - t < NOTIFY_TEST_LIMIT[1]]
        if len(_notify_test_hits) >= NOTIFY_TEST_LIMIT[0]:
            log.info("Discord test message not sent: too many test messages in the last minute")
            return jsonify({"success": False, "result": "rate_limited",
                            "message": "Too many test messages. Please wait a minute and try again."}), 429
        _notify_test_hits.append(now)
    ok, detail = _discord_post(url, NOTIFY_TEST_TEXT)
    # t306u: always log the outcome (never the URL), so the Railway log shows what Discord answered.
    if ok:
        log.info("Discord test message sent (%s)", detail)
    else:
        log.warning("Discord test message failed: %s", detail)
    switch = notify_switch_on()
    if ok:
        message = f"Sent ({detail}). Check your Discord channel."
        if not switch:
            message += " Alerts are switched off; the test is sent anyway."
    else:
        message = f"Failed: {detail}"
    return jsonify({"success": ok, "result": "sent" if ok else "failed", "detail": detail,
                    "message": message, "alerts_enabled": switch})


@app.post("/api/admin/sales")
def admin_sales():
    """Owner-only sales switch. Body: {api_key, sales_open: bool, message?} (or an owner session token)."""
    problem = require_owner()  # key is never stored or logged; t338: owner check first, then the body
    if problem:
        if problem[1] == 403 and not isinstance(getattr(g, "key_access_error", None), KeyAccessError):
            return err("Only the owner can change sales.", 403)
        return problem
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    if not isinstance(data.get("sales_open"), bool):
        return err("sales_open must be true or false.")
    conn = db()
    with conn:
        was_open, _ = get_sales(conn)
        set_sales(conn, data["sales_open"], data.get("message"))
        sales_open, message = get_sales(conn)
        if was_open != sales_open:
            notify_sales(conn, sales_open, "dashboard")   # t293u
    conn.close()
    log.info("Sales turned %s from the page", "ON" if sales_open else "OFF")
    return jsonify({"success": True, "sales_open": sales_open, "message": "" if sales_open else message})


@app.post("/api/admin/login")
def admin_login():
    """Body: {api_key}. Verifies the key belongs to OompaX with Torn and returns a 30-minute session token."""
    data = json_body()
    if data is None or not data.get("api_key"):
        return err("api_key is required.")
    blocked = owner_auth_blocked()
    if blocked:
        return blocked
    try:
        ku = torn_user(data.get("api_key"))
        player_id = ku[0]
    except TornError as e:
        if torn_error_status(e) < 500:
            record_owner_auth_failure()
        return err(str(e), torn_error_status(e))
    if player_id != OWNER_ID:
        record_owner_auth_failure()
        return err("Only the owner can open the dashboard.", 403)
    if user_access(ku)[0] == "public":  # t222u: customers may use Public keys, owner access may not
        record_owner_auth_failure()
        return err(OWNER_PUBLIC_KEY_MESSAGE, 403)
    token, exp = make_admin_token(player_id)
    resp = jsonify({"success": True, "token": token, "expires_at": exp})
    try:   # t341u: a successful owner login also excludes this browser from the visitor count (logout does not clear it)
        conn = db()
        try:
            with conn:
                if not visitor_cookie_valid(conn, request.cookies.get(VISITOR_COOKIE)):
                    visitor_set_cookie(resp, visitor_new_owner_token(conn))
        finally:
            conn.close()
    except Exception:
        log.warning("Visitor counter: could not set the owner exclusion cookie")
    return resp


@app.post("/api/admin/logout")
def admin_logout():
    """t327u: log out. Ends EVERY owner dashboard session (all browsers); log in again with the owner key."""
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        with conn:
            bump_admin_session_gen(conn)
    finally:
        conn.close()
    log.info("Owner logged out: all owner sessions ended")
    return jsonify({"success": True, "message": "Logged out. All owner sessions have ended."})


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


# ---- Underwriting / reserve (t198u) -------------------------------------------------------------------------------
# compute_liability() is section 1 of the owner-only underwriting & reserve report. It is a pure read of the database
# (no Torn calls, no writes) so later sections (premiums earned, expected claims, referral obligations, OD rates,
# profitability) can be added next to it in underwriting_report() without changing it.
LIABILITY_TOP_POLICIES = 25


def policy_max_claim_payout(conn, policy, now):
    """Largest single claim a policy row can still pay, from its own stored terms: per-row payout_version / tier_ladder
    (top tier), multiplier, the Overdose X flag stored at purchase, Happy Jump Ecstasy, and the loyalty bonus as of now.
    Returns (xanax, drug, tier)."""
    ptype = policy["policy_type"]
    tiers = tier_ladder_for(policy) if ptype in PAYOUT_TIERS else None
    best = (0, None, None)
    for drug in sorted(POLICY_DRUGS.get(ptype, ())):
        tier = len(tiers) if tiers else None
        total, _ = calc_payout(conn, policy, drug, now, tier=tier)
        if total > best[0]:
            best = (int(total), drug, tier)
    return best


def compute_liability(conn, now, reserve=None):
    """Maximum outstanding liability (Xanax) across paid, non-test, active policies that can still produce a claim
    (covered now, or ended less than CLAIM_GRACE ago with claims left), plus claims already filed and not yet paid.
    Per policy: possible claims = max_claims - claims_used (filed claims already count as used; denied ones are given
    back), limited by the Xanax doses left under a dose cap while coverage runs; each possible claim is valued at the
    policy's largest single payout (policy_max_claim_payout). This is an upper bound, not an expected cost."""
    rows = conn.execute("""SELECT * FROM policies WHERE status IN ('active', 'expired') AND paid_at IS NOT NULL AND test_mode = 0
                           AND claims_used < max_claims AND end_time IS NOT NULL AND end_time + ? > ?
                           ORDER BY id""", (CLAIM_GRACE, now)).fetchall()
    pols, by_type = [], {}
    tot = {"policies": 0, "covered_now": 0, "in_claim_window": 0, "remaining_claims": 0, "possible_claims": 0,
           "max_outstanding_liability": 0, "covered_now_liability": 0, "claim_window_liability": 0}
    for r in rows:
        remaining = int(r["max_claims"]) - int(r["claims_used"])
        covered = int(r["end_time"]) > now
        cap, used, left = dose_info(r)
        possible = remaining
        if covered and left is not None and _policy_field(r, "end_reason") != "dose_cap":
            possible = max(0, min(remaining, left))
            ecap = int(_policy_field(r, "ecstasy_dose_cap", 0) or 0)
            if ecap > 0 and int(_policy_field(r, "ecstasy_doses_used") or 0) < ecap:
                possible = remaining   # t425u: Happy Jump stays covered until both the Xanax and Ecstasy caps are reached
        per, drug, tier = policy_max_claim_payout(conn, r, now)
        exposure = possible * per
        mult = _policy_field(r, "multiplier") or policy_multiplier(r["policy_type"], r["premium"]) or 1
        tot["policies"] += 1
        tot["covered_now" if covered else "in_claim_window"] += 1
        tot["remaining_claims"] += remaining
        tot["possible_claims"] += possible
        tot["max_outstanding_liability"] += exposure
        tot["covered_now_liability" if covered else "claim_window_liability"] += exposure
        key = (r["policy_type"], int(mult))
        g = by_type.setdefault(key, {"policy_type": r["policy_type"], "name": policy_display_name(r["policy_type"]),
                                     "multiplier": int(mult), "policies": 0, "possible_claims": 0, "liability": 0})
        g["policies"] += 1; g["possible_claims"] += possible; g["liability"] += exposure
        pols.append({"policy_id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"],
                     "policy_type": r["policy_type"], "name": policy_display_name(r["policy_type"]),
                     "multiplier": int(mult), "overdose_x": bool(r["has_overdose_x"]),
                     "payout_version": _policy_field(r, "payout_version"), "tier_ladder": _policy_field(r, "tier_ladder"),
                     "claims_left": remaining, "dose_cap": cap, "doses_used": used, "doses_left": left,
                     "possible_claims": possible, "max_claim_payout": per, "max_claim_drug": drug, "max_claim_tier": tier,
                     "liability": exposure, "covered_now": covered, "end_time": r["end_time"]})
    claims = conn.execute("""SELECT c.status, c.payout, p.* FROM claims c JOIN policies p ON p.id = c.policy_id
                             WHERE c.status IN ('pending', 'needs_review') AND p.test_mode = 0""").fetchall()
    owed = {"to_pay_count": 0, "to_pay_xanax": 0, "review_count": 0, "review_stored_xanax": 0, "review_upper_xanax": 0}
    for c in claims:
        stored = int(c["payout"] or 0)
        if c["status"] == "pending":
            owed["to_pay_count"] += 1; owed["to_pay_xanax"] += stored
        else:  # needs review: stored payout may be 0 (e.g. tier unknown); the upper bound is the policy's largest claim
            owed["review_count"] += 1; owed["review_stored_xanax"] += stored
            owed["review_upper_xanax"] += max(stored, policy_max_claim_payout(conn, c, now)[0])
    total = tot["max_outstanding_liability"] + owed["to_pay_xanax"] + owed["review_upper_xanax"]
    res = {"configured": False, "source": None, "xanax": None, "covers": None, "shortfall": None, "ratio": None}
    if reserve is not None:
        res.update({"configured": True, "source": "request", "xanax": int(reserve),
                    "covers": int(reserve) >= total, "shortfall": max(0, total - int(reserve)),
                    "ratio": round(int(reserve) / total, 3) if total else None})
    else:
        # t448u: no what-if reserve typed -> compare with the Xanax held, read exactly as At-a-glance reads it
        st = reserve_status(conn, now)
        if st["xanax"] is not None:
            held = int(st["xanax"])
            held_label = st["source_label"]
            res.update({"configured": True, "source": st["source"], "source_label": held_label, "xanax": held,
                        "covers": held >= total, "shortfall": max(0, total - held),
                        "ratio": round(held / total, 3) if total else None})
    res["source_label"] = res.get("source_label") or ("what-if input (not stored)" if reserve is not None else None)
    pols.sort(key=lambda x: (-x["liability"], x["policy_id"]))
    return {"generated_at": now, "unit": "xanax", "totals": tot, "claims_owed": owed,
            "total_exposure": total, "reserve": res,
            "by_type": sorted(by_type.values(), key=lambda g: (-g["liability"], g["policy_type"], g["multiplier"])),
            "top_policies": pols[:LIABILITY_TOP_POLICIES], "policy_count": len(pols),
            "basis": ("Upper bound: every claim left is valued at the policy's largest payout under its own stored terms "
                      "(payout version, tier ladder top tier, multiplier, Overdose X at purchase, loyalty bonus now). "
                      "Excludes test purchases. Claims already filed count once, under claims owed.")}


def _uw_sold_policies(conn):
    """Sold policies for underwriting: paid, not an owner test purchase, active or replaced, not refunded (SOLD_POLICY_SQL)."""
    return conn.execute(f"SELECT p.* FROM policies p WHERE {SOLD_POLICY_SQL} ORDER BY p.id").fetchall()


def _uw_key(r):
    return (r["policy_type"], int(_policy_mult(r) or 1))


def _uw_group(key):
    return {"policy_type": key[0], "name": policy_display_name(key[0]), "multiplier": key[1]}


def policy_earned_fraction(r, now):
    """Share of a sold policy's premium that is earned at `now`.
    Fully earned (1.0) once coverage has ended (end_time reached, including a dose cap, which moves end_time to the cap
    time), once every claim is used, or once the policy was replaced by a re-buy (coverage stopped, premium kept).
    Otherwise pro-rata over the coverage period: (now - paid_at) / (end_time - paid_at)."""
    if r["status"] == "replaced" or int(r["claims_used"] or 0) >= int(r["max_claims"] or 0):
        return 1.0
    paid, end = r["paid_at"], r["end_time"]
    if not paid or not end or end <= paid or now >= end:
        return 1.0
    return max(0.0, min(1.0, (now - paid) / (end - paid)))


def uw_premiums(conn, now):
    """Collected and earned premiums (whole Xanax; earned is rounded to 2 decimals), by policy type and multiplier."""
    groups, tot = {}, {"policies": 0, "collected": 0, "earned": 0.0, "fully_earned_policies": 0, "in_force_policies": 0}
    for r in _uw_sold_policies(conn):
        prem = int(r["premium"] or 0)
        f = policy_earned_fraction(r, now)
        g = groups.setdefault(_uw_key(r), dict(_uw_group(_uw_key(r)), policies=0, collected=0, earned=0.0))
        g["policies"] += 1; g["collected"] += prem; g["earned"] += prem * f
        tot["policies"] += 1; tot["collected"] += prem; tot["earned"] += prem * f
        tot["fully_earned_policies" if f >= 1.0 else "in_force_policies"] += 1
    rows = []
    for g in sorted(groups.values(), key=lambda g: (g["policy_type"], g["multiplier"])):
        g["earned"] = round(g["earned"], 2); g["unearned"] = round(g["collected"] - g["earned"], 2)
        rows.append(g)
    tot["earned"] = round(tot["earned"], 2); tot["unearned"] = round(tot["collected"] - tot["earned"], 2)
    test = conn.execute("SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies WHERE paid_at IS NOT NULL AND test_mode = 1").fetchone()
    refunded = conn.execute("""SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies
                               WHERE paid_at IS NOT NULL AND test_mode = 0 AND refund_status = 'refunded'""").fetchone()
    return {"totals": tot, "by_type": rows,
            "excluded": {"test_policies": test[0], "test_premium": test[1], "refunded_policies": refunded[0], "refunded_premium": refunded[1]},
            "method": ("Collected = premium of every paid, non-test, non-refunded policy (active or replaced). Earned = pro-rata "
                       "over each policy's coverage (time since payment / coverage length); fully earned once coverage ends "
                       "(time or dose cap), every claim is used, or the policy is replaced by a re-buy.")}


def _uw_claim_rows(conn):
    return conn.execute("""SELECT c.id AS claim_id, c.status AS claim_status, c.payout AS claim_payout, p.*
                           FROM claims c JOIN policies p ON p.id = c.policy_id WHERE p.test_mode = 0""").fetchall()


def uw_claims(conn, now):
    """Paid and outstanding claims (Xanax, from each claim's stored payout, which was computed under the policy's own
    terms: payout version, multiplier, ODX, tier). In-review claims also get an upper bound (the policy's largest claim)."""
    blank = lambda: {"paid_count": 0, "paid_xanax": 0, "to_pay_count": 0, "to_pay_xanax": 0, "review_count": 0,
                     "review_stored_xanax": 0, "review_upper_xanax": 0, "denied_count": 0}
    tot, groups = blank(), {}
    for c in _uw_claim_rows(conn):
        g = groups.setdefault(_uw_key(c), dict(_uw_group(_uw_key(c)), **blank()))
        st, amt = c["claim_status"], int(c["claim_payout"] or 0)
        for a in (tot, g):
            if st == "paid":
                a["paid_count"] += 1; a["paid_xanax"] += amt
            elif st == "pending":
                a["to_pay_count"] += 1; a["to_pay_xanax"] += amt
            elif st == "needs_review":
                a["review_count"] += 1; a["review_stored_xanax"] += amt
            elif st == "rejected":
                a["denied_count"] += 1
        if st == "needs_review":
            up = max(amt, policy_max_claim_payout(conn, c, now)[0])
            tot["review_upper_xanax"] += up; g["review_upper_xanax"] += up
    for r in conn.execute("""SELECT r.amount_xanax AS refund_xanax, p.*
                             FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                             WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'"""):
        g = groups.setdefault(_uw_key(r), dict(_uw_group(_uw_key(r)), **blank()))
        amt = int(r["refund_xanax"] or 0)
        for a in (tot, g):
            a["paid_count"] += 1; a["paid_xanax"] += amt
    try:
        rew = conn.execute("SELECT COUNT(*), COALESCE(SUM(amount_xanax), 0) FROM referral_rewards WHERE status = 'paid'").fetchone()
    except sqlite3.Error:
        rew = (0, 0)
    tot["paid_count"] += int(rew[0] or 0)
    tot["paid_xanax"] += int(rew[1] or 0)
    tot["outstanding_xanax"] = tot["to_pay_xanax"] + tot["review_stored_xanax"]
    for g in groups.values():
        g["outstanding_xanax"] = g["to_pay_xanax"] + g["review_stored_xanax"]
    return {"totals": tot, "by_type": sorted(groups.values(), key=lambda g: (g["policy_type"], g["multiplier"])),
            "method": ("Every claim on a non-test policy (refunded policies included: a paid claim is still a cost), plus paid "
                       "Happy Jump refunds and paid referral payouts counted as claim payments. Amounts are each payout's stored "
                       "Xanax. Outstanding = to pay + in review (calculated amount); the in-review upper bound values each at the "
                       "policy's largest claim.")}


UW_MIN_SAMPLE = 5        # fewer completed policies (or overdoses) than this: "insufficient data", no estimate
UW_LOW_SAMPLE = 30       # fewer than this: estimate shown, labelled "low sample"


def _uw_sample(n):
    return "insufficient data" if n < UW_MIN_SAMPLE else ("low sample" if n < UW_LOW_SAMPLE else "ok")


def _uw_severity(conn, r, now, hist_per1x):
    """Expected Xanax for one future claim on policy row r. Fixed-payout types: calc_payout under the row's own terms
    (payout version, multiplier, ODX flag, loyalty now) for its main covered drug (Xanax when covered). Tiered types:
    the historical average claim per 1x for that type (paid / to-pay claims) times the row's multiplier, else the mean of
    the row's ladder (Standard or ODX column) times the multiplier."""
    ptype = r["policy_type"]
    mult = int(_policy_mult(r) or 1)
    if ptype in PAYOUT_TIERS:
        if hist_per1x is not None:
            return hist_per1x * mult, "historical average per 1x"
        lad = tier_ladder_for(r)
        col = 1 if _policy_field(r, "has_overdose_x", 0) else 0
        return sum(t[col] for t in lad) / len(lad) * mult, "ladder average"
    drugs = POLICY_DRUGS.get(ptype, {"xanax"})
    drug = "xanax" if "xanax" in drugs else sorted(drugs)[0]
    return float(calc_payout(conn, r, drug, now)[0]), "policy terms"


def uw_expected_claims(conn, now):
    """Expected future claims on in-force policies. Frequency per policy type = non-denied claims / completed policies
    (coverage over and the 24h claim window closed, or every claim used, or replaced). Each in-force policy expects
    min(claims left, frequency x share of coverage still to run) claims, each valued by _uw_severity."""
    pols = _uw_sold_policies(conn)
    live = collections.defaultdict(list)
    for c in _uw_claim_rows(conn):
        if c["claim_status"] != "rejected":
            live[c["id"]].append(c)
    hist = {}
    for r in pols:
        h = hist.setdefault(r["policy_type"], {"completed": 0, "claims": 0, "sev_sum": 0.0, "sev_n": 0})
        done = (r["status"] == "replaced" or int(r["claims_used"] or 0) >= int(r["max_claims"] or 0)
                or (r["end_time"] and r["end_time"] + CLAIM_GRACE <= now))
        if done:
            h["completed"] += 1
            h["claims"] += len(live.get(r["id"], []))
        for c in live.get(r["id"], []):
            if c["claim_status"] in ("paid", "pending") and c["claim_payout"]:
                h["sev_sum"] += int(c["claim_payout"]) / max(1, int(_policy_mult(r) or 1)); h["sev_n"] += 1
    rows, tot = {}, {"in_force_policies": 0, "expected_claims": 0.0, "expected_xanax": 0.0,
                     "insufficient_policies": 0, "insufficient_max_liability": 0}
    for r in pols:
        f = policy_earned_fraction(r, now)
        if f >= 1.0:
            continue
        t = r["policy_type"]; h = hist.get(t, {"completed": 0, "claims": 0, "sev_sum": 0.0, "sev_n": 0})
        sample = _uw_sample(h["completed"])
        g = rows.setdefault(t, {"policy_type": t, "name": policy_display_name(t), "completed_policies": h["completed"],
                                "historical_claims": h["claims"],
                                "frequency": round(h["claims"] / h["completed"], 4) if h["completed"] else None,
                                "sample": sample, "in_force_policies": 0, "expected_claims": None, "expected_xanax": None,
                                "severity_basis": None})
        g["in_force_policies"] += 1; tot["in_force_policies"] += 1
        left = max(0, int(r["max_claims"]) - int(r["claims_used"]))
        if sample == "insufficient data":
            tot["insufficient_policies"] += 1
            tot["insufficient_max_liability"] += left * policy_max_claim_payout(conn, r, now)[0]
            continue
        exp_n = min(left, h["claims"] / h["completed"] * (1.0 - f))
        sev, basis = _uw_severity(conn, r, now, (h["sev_sum"] / h["sev_n"]) if h["sev_n"] else None)
        g["expected_claims"] = round((g["expected_claims"] or 0) + exp_n, 4)
        g["expected_xanax"] = round((g["expected_xanax"] or 0) + exp_n * sev, 2)
        g["severity_basis"] = basis
        tot["expected_claims"] += exp_n; tot["expected_xanax"] += exp_n * sev
    tot["expected_claims"] = round(tot["expected_claims"], 4); tot["expected_xanax"] = round(tot["expected_xanax"], 2)
    return {"totals": tot, "by_type": sorted(rows.values(), key=lambda g: g["policy_type"]),
            "thresholds": {"insufficient_below": UW_MIN_SAMPLE, "low_sample_below": UW_LOW_SAMPLE},
            "method": (f"Claim frequency per policy type = non-denied claims / completed policies. Each in-force policy expects "
                       f"min(claims left, frequency x share of coverage left) claims, valued under its own terms (tiered types: "
                       f"historical average claim per 1x, else ladder average, x multiplier). Fewer than {UW_MIN_SAMPLE} completed "
                       f"policies = insufficient data (no estimate; their maximum liability is shown instead); fewer than "
                       f"{UW_LOW_SAMPLE} = low sample.")}


def _merge_intervals(iv):
    out = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def uw_od_rates(conn, now):
    """Overdose rates during coverage. Exposure = covered days per drug (union of each player's coverage periods of sold,
    non-test policies covering that drug, up to now). An overdose counts for drug d when its detection window ends inside
    such a period. The app has no risk classes; the closest existing dimension is the Overdose X flag recorded at purchase
    (ODX vs Standard), plus the policy type."""
    pols = _uw_sold_policies(conn)
    iv = {"drug": collections.defaultdict(list), "class": collections.defaultdict(list), "type": collections.defaultdict(list)}
    for r in pols:
        a, b = r["paid_at"], min(int(r["end_time"] or 0), now)
        if not a or b <= a:
            continue
        odx = "Overdose X" if _policy_field(r, "has_overdose_x", 0) else "Standard"
        for d in POLICY_DRUGS.get(r["policy_type"], ()):
            iv["drug"][(r["player_id"], d)].append((a, b))
            iv["class"][(r["player_id"], d, odx)].append((a, b))
            iv["type"][(r["player_id"], r["policy_type"], d)].append((a, b))
    merged = {k: {kk: _merge_intervals(v) for kk, v in m.items()} for k, m in iv.items()}
    ods = conn.execute("SELECT player_id, drug, window_end FROM overdoses WHERE drug IS NOT NULL").fetchall()
    def inside(ivs, t):
        return any(a <= t <= b for a, b in ivs)
    def table(kind, keyf, labelf):
        agg = {}
        for k, ivs in merged[kind].items():
            g = agg.setdefault(keyf(k), {"exposure_seconds": 0, "overdoses": 0})
            g["exposure_seconds"] += sum(b - a for a, b in ivs)
        by_player = collections.defaultdict(list)
        for k, ivs in merged[kind].items():
            by_player[k[0]].append((k, ivs))
        for o in ods:
            for k, ivs in by_player.get(o["player_id"], ()):
                if k[-1 if kind != "class" else 1] == o["drug"] and inside(ivs, o["window_end"]):
                    agg[keyf(k)]["overdoses"] += 1
        rows = []
        for key, g in sorted(agg.items()):
            days = g["exposure_seconds"] / 86400
            rows.append(dict(labelf(key), covered_days=round(days, 2), overdoses=g["overdoses"],
                             per_100_days=round(100 * g["overdoses"] / days, 2) if days > 0 else None,
                             sample=_uw_sample(g["overdoses"]) if days >= 1 else "insufficient data"))
        return rows
    dn = lambda d: DRUG_DISPLAY.get(d, d.title())
    by_drug = table("drug", lambda k: k[1], lambda d: {"drug": d, "drug_name": dn(d)})
    by_class = table("class", lambda k: (k[1], k[2]), lambda k: {"drug": k[0], "drug_name": dn(k[0]), "risk_class": k[1]})
    by_type = table("type", lambda k: (k[1], k[2]), lambda k: {"policy_type": k[0], "name": policy_display_name(k[0]),
                                                              "drug": k[1], "drug_name": dn(k[1])})
    return {"by_drug": by_drug, "by_risk_class": by_class, "by_policy_type": by_type,
            "risk_classes": None, "risk_class_basis": "Overdose X flag at purchase (the app has no risk classes)",
            "method": ("Overdoses per 100 covered days. Covered days = union of each player's coverage periods per drug "
                       "(sold, non-test policies, up to now). An overdose counts when its detection window ends in a covered "
                       f"period for that drug. Fewer than {UW_MIN_SAMPLE} overdoses = insufficient data; fewer than "
                       f"{UW_LOW_SAMPLE} = low sample. Risk class = Overdose X at purchase: the app stores no other risk class.")}


def uw_referral_obligations(conn, now):
    """Outstanding referral obligations, from referral_reconciliation (queued payouts, accrued carry, ledger issues)
    plus the referral cost to date (credited commissions + non-void welcome rewards)."""
    rec = referral_reconciliation(conn, now)
    q = rec["owed_unpaid"]["queued"]
    comm_cost = conn.execute("SELECT COALESCE(SUM(amount_hundredths), 0) FROM referral_commissions WHERE status = 'credited'").fetchone()[0]
    welcome_cost = conn.execute("SELECT COALESCE(SUM(amount_xanax), 0) FROM referral_rewards WHERE kind = 'welcome' AND status != 'void'").fetchone()[0]
    carry = int(rec["owed_unpaid"]["carry_hundredths"])
    queued = int(rec["owed_unpaid"]["queued_xanax"])
    return {"queued_count": len(q), "queued_xanax": queued,
            "queued_commission_xanax": sum(int(x["amount_xanax"]) for x in q if x["kind"] == "commission"),
            "queued_welcome_xanax": sum(int(x["amount_xanax"]) for x in q if x["kind"] == "welcome"),
            "carry_hundredths": carry, "carry": fmt_hundredths(carry),
            "outstanding_xanax": round(queued + carry / 100, 2),
            "marked_paid_no_transfer_count": rec["marked_paid_no_transfer"]["count"],
            "marked_paid_no_transfer_xanax": rec["marked_paid_no_transfer"]["xanax"],
            "issues": rec["issues"],
            "cost_to_date_xanax": round(int(comm_cost) / 100 + int(welcome_cost), 2),
            "commission_cost_xanax": round(int(comm_cost) / 100, 2), "welcome_cost_xanax": int(welcome_cost),
            "method": ("Outstanding = queued payouts (commission + welcome) + accrued commission not yet a whole Xanax. Paid "
                       "payouts are marked by hand; the app records no transfer, so they cannot be confirmed (see the "
                       "reconciliation report).")}


def uw_profitability(conn, now):
    """Realized profitability by policy type and multiplier: earned premium - paid claims - outstanding claims (to pay +
    in review, calculated amount) - referral commissions credited on those policies. Welcome rewards are not tied to a
    policy and are shown as one unallocated line. Loss ratio = (paid + outstanding claims) / earned premium."""
    groups = {}
    def g_for(r):
        k = _uw_key(r)
        return groups.setdefault(k, dict(_uw_group(k), policies=0, collected=0, earned=0.0, paid_claims=0,
                                         outstanding_claims=0, commissions=0.0))
    for r in _uw_sold_policies(conn):
        g = g_for(r); g["policies"] += 1; g["collected"] += int(r["premium"] or 0)
        g["earned"] += int(r["premium"] or 0) * policy_earned_fraction(r, now)
    for c in _uw_claim_rows(conn):
        g = g_for(c); amt = int(c["claim_payout"] or 0)
        if c["claim_status"] == "paid":
            g["paid_claims"] += amt
        elif c["claim_status"] in ("pending", "needs_review"):
            g["outstanding_claims"] += amt
    for r in conn.execute("""SELECT r.amount_xanax AS refund_xanax, p.*
                             FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                             WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'"""):
        g_for(r)["paid_claims"] += int(r["refund_xanax"] or 0)
    for r in conn.execute("""SELECT p.*, rc.amount_hundredths AS rc_amt FROM referral_commissions rc JOIN policies p ON p.id = rc.policy_id
                             WHERE rc.status = 'credited' AND p.test_mode = 0"""):
        g_for(r)["commissions"] += int(r["rc_amt"]) / 100
    rows = []
    for g in sorted(groups.values(), key=lambda g: (g["policy_type"], g["multiplier"])):
        claims = g["paid_claims"] + g["outstanding_claims"]
        g["earned"] = round(g["earned"], 2); g["commissions"] = round(g["commissions"], 2)
        g["profit"] = round(g["earned"] - claims - g["commissions"], 2)
        g["loss_ratio"] = _ratio(claims, g["earned"])
        g["combined_ratio"] = _ratio(claims + g["commissions"], g["earned"])
        rows.append(g)
    welcome = int(conn.execute("SELECT COALESCE(SUM(amount_xanax), 0) FROM referral_rewards WHERE kind = 'welcome' AND status != 'void'").fetchone()[0])
    tot = {k: round(sum(g[k] for g in rows), 2) for k in ("policies", "collected", "earned", "paid_claims", "outstanding_claims", "commissions")}
    tot["welcome_rewards"] = welcome
    claims = tot["paid_claims"] + tot["outstanding_claims"]
    tot["profit"] = round(tot["earned"] - claims - tot["commissions"] - welcome, 2)
    tot["loss_ratio"] = _ratio(claims, tot["earned"])
    tot["combined_ratio"] = _ratio(claims + tot["commissions"] + welcome, tot["earned"])
    return {"totals": tot, "by_type": rows,
            "method": ("Profit = earned premium - paid claims (including paid Happy Jump refunds) - outstanding claims (to pay + "
                       "in review, calculated) - referral commissions credited on the policy; welcome rewards are not tied to a "
                       "policy and are taken off the total only (referral payouts are counted in referral costs, not double-counted "
                       "in paid claims). Loss ratio = claims / earned premium; combined ratio adds referral costs. Excludes test "
                       "purchases; refunded policies add no premium but their claims count.")}


def _uw_last_xanax_price(conn):
    r = conn.execute("""SELECT xanax_price_usd, price_recorded_at FROM claims WHERE xanax_price_usd IS NOT NULL
                        ORDER BY COALESCE(price_recorded_at, paid_at) DESC, id DESC LIMIT 1""").fetchone()
    return (int(r["xanax_price_usd"]), r["price_recorded_at"]) if r else (None, None)


def uw_reserves(conn, now, liability, claims, expected, referrals, reserve=None, cash=None):
    """Available reserves vs what is owed. t448u: the Xanax held comes from reserve_status (the same figure At-a-glance
    shows: Torn inventory, your manual count, or the app's ledger estimate) unless the owner types a what-if Xanax amount,
    which overrides it and is never stored. Cash is never fetched; it only counts when entered as a what-if ($),
    converted at the configured Xanax price."""
    max_need = round(liability["total_exposure"] + referrals["outstanding_xanax"], 2)
    exp_need = round(claims["totals"]["to_pay_xanax"] + claims["totals"]["review_stored_xanax"]
                     + expected["totals"]["expected_xanax"] + referrals["outstanding_xanax"], 2)
    last_price, price_at = _uw_last_xanax_price(conn)
    price = configured_xanax_price(conn)
    cash_x = round(cash / price, 2) if (cash is not None and price) else None
    st = reserve_status(conn, now)
    held = int(st["xanax"]) if st["xanax"] is not None else None
    held_src = st["source"] if held is not None else None
    held_label = st["source_label"] if held is not None else None
    what_if = reserve is not None or cash is not None
    xan = reserve if reserve is not None else held
    avail = None
    if xan is not None or cash_x is not None:
        avail = round((xan or 0) + (cash_x or 0), 2)
    if reserve is not None:
        source = "what-if input (not stored)"
    elif held is not None:
        source = held_label + (" + cash what-if (not stored)" if cash is not None else "")
    elif cash_x is not None:
        source = "what-if input (not stored)"
    else:
        source = None
    gap = None
    if held is None and reserve is None:
        gap = "No Xanax count is available from Torn inventory, a manual count or the app's records."
    return {"data_available": avail is not None, "gap": gap,
            "xanax_reserve": xan, "cash_reserve": cash, "source": source,
            "what_if": what_if, "held_xanax": held, "held_source": held_src, "held_source_label": held_label,
            "held_as_of": st["as_of"] if held is not None else None,
            "xanax_used_from": ("what-if" if reserve is not None else (held_src if held is not None else None)),
            "xanax_price_usd": price, "last_claim_xanax_price_usd": last_price, "xanax_price_recorded_at": price_at,
            "cash_in_xanax": cash_x,
            "available_xanax": avail, "max_need_xanax": max_need, "expected_need_xanax": exp_need,
            "covers_max": None if avail is None else avail >= max_need,
            "covers_expected": None if avail is None else avail >= exp_need,
            "shortfall_max": None if avail is None else round(max(0, max_need - avail), 2),
            "surplus_max": None if avail is None else round(max(0, avail - max_need), 2),
            "method": ("Maximum need = total liability exposure (maximum outstanding + claims to pay + in-review upper bound) + "
                       "referral obligations. Expected need = claims to pay + in review (calculated) + expected future claims "
                       "+ referral obligations. Xanax held is read the same way as At-a-glance (Torn inventory, your manual "
                       "count, or the app's records). Cash is converted at the configured Xanax price.")}


UW_SECTIONS = ["liability", "premiums", "claims", "expected", "od_rates", "referrals", "reserves", "profitability"]


def underwriting_report(conn, now, reserve=None, cash=None):
    """Owner-only Underwriting & Reserves report. Every section is a read of the database (no Torn calls, no writes) and
    excludes owner test purchases. `reserve` (Xanax) / `cash` ($) are optional what-if inputs, never stored."""
    out = {"generated_at": now, "sections": list(UW_SECTIONS), "liability": compute_liability(conn, now, reserve),
           "premiums": uw_premiums(conn, now), "claims": uw_claims(conn, now),
           "expected": uw_expected_claims(conn, now), "od_rates": uw_od_rates(conn, now),
           "referrals": uw_referral_obligations(conn, now), "profitability": uw_profitability(conn, now)}
    out["reserves"] = uw_reserves(conn, now, out["liability"], out["claims"], out["expected"], out["referrals"], reserve, cash)
    return out


def _uw_int_param(data, name):
    """Optional whole-number what-if input from the JSON body or the query string. Returns (value, error)."""
    raw = data.get(name) if isinstance(data, dict) else None
    if raw is None:
        raw = request.args.get(name)
    if raw in (None, ""):
        return None, None
    val = to_int(raw)
    if val is None or isinstance(raw, bool) or val < 0:
        return None, f"{name} must be a whole number (0 or more)."
    return val, None


@app.route("/api/admin/underwriting", methods=["GET", "POST"])
def admin_underwriting():
    """Owner-only Underwriting & Reserves dashboard data. Optional what-if inputs (never stored): reserve (Xanax), cash ($)."""
    problem = require_owner()
    if problem:
        return problem
    data = json_body() if request.method == "POST" else None
    reserve, e = _uw_int_param(data, "reserve")
    cash, e2 = _uw_int_param(data, "cash")
    if e or e2:
        return err(e or e2)
    conn = db()
    try:
        return jsonify(underwriting_report(conn, int(time.time()), reserve, cash))
    finally:
        conn.close()


@app.route("/api/admin/liability", methods=["GET", "POST"])
def admin_liability():
    """Owner-only maximum outstanding liability. Optional what-if reserve (whole Xanax, not stored): ?reserve=N or
    {"reserve": N}. No reserve setting is stored by the app."""
    problem = require_owner()
    if problem:
        return problem
    data = json_body() if request.method == "POST" else None
    raw = (data or {}).get("reserve") if isinstance(data, dict) else None
    if raw is None:
        raw = request.args.get("reserve")
    reserve = None
    if raw not in (None, ""):
        reserve = to_int(raw)
        if reserve is None or isinstance(raw, bool) or reserve < 0:
            return err("reserve must be a whole number of Xanax (0 or more).")
    conn = db()
    try:
        return jsonify(underwriting_report(conn, int(time.time()), reserve))
    finally:
        conn.close()


# ----------------------------------------------------------------------------- owner Profit & Loss
def compute_owner_pnl(conn, now=None):
    """Read-only cash-basis P&L in TCT (UTC). Every amount is counted when it was received or paid.
    Premiums include every paid non-test policy, including rejected ones, as in the Revenue vs payouts report.
    Rejected-policy refunds are deducted once, when the refund is marked paid, together with paid Happy Jump refunds.
    Unmatched payments and their refunds are not policy premiums and are excluded on both sides.
    Referral credits are not deducted until the resulting referral reward is paid."""
    now = int(time.time()) if now is None else int(now)
    utc = datetime.timezone.utc
    today = datetime.datetime.fromtimestamp(now, utc).date()
    price = configured_xanax_price(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def start_of(day, kind):
        if kind == "daily":
            return day
        if kind == "weekly":
            return day - datetime.timedelta(days=day.weekday())
        if kind == "monthly":
            return day.replace(day=1)
        return day.replace(month=1, day=1)

    def shift(day, kind, n):
        if kind == "daily":
            return day + datetime.timedelta(days=n)
        if kind == "weekly":
            return day + datetime.timedelta(weeks=n)
        if kind == "monthly":
            m = day.year * 12 + day.month - 1 + n
            return datetime.date(m // 12, m % 12 + 1, 1)
        return datetime.date(day.year + n, 1, 1)

    def stamp(day):
        return int(datetime.datetime(day.year, day.month, day.day, tzinfo=utc).timestamp())

    def blank(kind, start):
        end = shift(start, kind, 1)
        last = end - datetime.timedelta(days=1)
        label = start.isoformat() if kind == "daily" else f"{start.isoformat()} – {last.isoformat()}"
        return {
            "start": stamp(start), "end": stamp(end),
            "start_date": start.isoformat(), "end_date": last.isoformat(), "label": label,
            "current": start == start_of(today, kind),
            "premiums_xanax": 0, "premiums_usd": 0, "policies_count": 0,
            "claims_xanax": 0, "claims_usd": 0, "claims_count": 0,
            "refunds_xanax": 0, "refunds_usd": 0, "refunds_count": 0,
            "happy_jump_refunds_xanax": 0, "happy_jump_refunds_usd": 0, "happy_jump_refunds_count": 0,
            "rejected_refunds_xanax": 0, "rejected_refunds_usd": 0, "rejected_refunds_count": 0,
            "referrals_xanax": 0, "referrals_usd": 0, "referrals_count": 0,
        }

    entries = []

    def add(category, ts, amount, usd=None):
        if ts is None:
            return
        day = datetime.datetime.fromtimestamp(int(ts), utc).date()
        if day > today:
            return
        amount = int(amount or 0)
        usd = amount * price if usd is None else usd
        entries.append((category, day, amount, usd))

    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN")
    try:
        for r in conn.execute("""SELECT p.paid_at, p.premium FROM policies p
                                 WHERE p.paid_at IS NOT NULL AND COALESCE(p.test_mode, 0) = 0
                                   AND COALESCE(p.status, '') NOT IN ('pending', 'unpaid')"""):
            add("premiums", r[0], r[1])
        for r in conn.execute("""SELECT COALESCE(c.paid_at, c.reviewed_at, c.created_at), c.payout, c.usd_value
                                 FROM claims c JOIN policies p ON p.id = c.policy_id
                                 WHERE c.status = 'paid' AND COALESCE(p.test_mode, 0) = 0"""):
            add("claims", r[0], r[1], r[2])
        if "policy_refunds" in tables:
            for r in conn.execute("""SELECT COALESCE(r.resolved_at, r.created_at), r.amount_xanax, r.usd_value
                                     FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                                     WHERE r.status = 'paid' AND COALESCE(p.test_mode, 0) = 0
                                       AND p.paid_at IS NOT NULL"""):
                add("happy_jump_refunds", r[0], r[1], r[2])
        for r in conn.execute("""SELECT COALESCE(p.refunded_at, p.paid_at), p.premium FROM policies p
                                 WHERE p.refund_status = 'refunded' AND p.paid_at IS NOT NULL
                                   AND COALESCE(p.test_mode, 0) = 0
                                   AND COALESCE(p.status, '') NOT IN ('pending', 'unpaid')"""):
            add("rejected_refunds", r[0], r[1])
        if "referral_rewards" in tables:
            for r in conn.execute("""SELECT COALESCE(paid_at, created_at), amount_xanax, usd_value
                                     FROM referral_rewards WHERE status = 'paid'"""):
                add("referrals", r[0], r[1], r[2])
        owed = conn.execute("""SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies
                               WHERE status = 'rejected' AND refund_status IS NULL AND paid_at IS NOT NULL
                                 AND COALESCE(test_mode, 0) = 0""").fetchone()
    finally:
        if own_tx:
            conn.rollback()

    counts = {"premiums": "policies_count", "claims": "claims_count", "refunds": "refunds_count",
              "happy_jump_refunds": "happy_jump_refunds_count", "rejected_refunds": "rejected_refunds_count",
              "referrals": "referrals_count"}
    years = sorted({e[1].year for e in entries} | {today.year}, reverse=True)
    current, history = {}, {}
    for kind, n in (("daily", 7), ("weekly", 8), ("monthly", 12), ("annual", 0)):
        first = start_of(today, kind)
        starts = [datetime.date(y, 1, 1) for y in years] if kind == "annual" else [shift(first, kind, -i) for i in range(n)]
        buckets = {s: blank(kind, s) for s in starts}
        for category, day, amount, usd in entries:
            b = buckets.get(start_of(day, kind))
            if b is None:
                continue
            for cat in ((category, "refunds") if category in ("happy_jump_refunds", "rejected_refunds") else (category,)):
                b[cat + "_xanax"] += amount
                b[cat + "_usd"] += usd
                b[counts[cat]] += 1
        for b in buckets.values():
            for unit in ("xanax", "usd"):
                b["net_" + unit] = (b["premiums_" + unit] - b["claims_" + unit]
                                    - b["refunds_" + unit] - b["referrals_" + unit])
            b["margin_pct"] = round(b["net_xanax"] / b["premiums_xanax"] * 100, 2) if b["premiums_xanax"] > 0 else None
        current[kind] = buckets[first]
        history[kind] = [buckets[s] for s in starts]

    return {"timezone": "TCT (UTC)", "generated_at": now, "xanax_price_usd": price,
            "current": current, "history": history,
            "refunds_owed": {"count": int(owed[0]), "xanax": int(owed[1])}}


@app.route("/api/admin/pnl", methods=["GET"])
def admin_pnl():
    """Owner-only daily, weekly, monthly and annual Profit & Loss."""
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(compute_owner_pnl(conn, int(time.time())))
    finally:
        conn.close()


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


@app.route("/api/admin/stats", methods=["GET", "POST"])
def admin_stats():
    """Owner-only stats: policies sold/registered, claims by status, Xanax paid and its $ equivalent."""
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(owner_stats(conn, int(time.time())))
    finally:
        conn.close()


@app.route("/api/admin/referrals", methods=["GET", "POST"])
def admin_referrals():
    """Owner-only referral reporting, payout queue and settings."""
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        with conn:
            referral_sweep(conn, now)
            return jsonify(referral_report(conn, now))
    finally:
        conn.close()


@app.post("/api/admin/referrals/run-payouts")
def admin_referral_run():
    problem = require_owner()
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        with conn:
            made = run_referral_payouts(conn, now)
    finally:
        conn.close()
    return jsonify({"success": True, "created": made,
                    "message": f"{len(made)} new payout(s) queued." if made else "No referrer has a whole Xanax to pay out yet."})


@app.post("/api/admin/referrals/rewards/<int:reward_id>/<action>")
def admin_referral_reward(reward_id, action):
    if action not in ("paid", "void"):
        return err("Not found", 404)
    return _admin_action(lambda conn, rid, now: action_referral_reward(conn, rid, action, now), reward_id)


@app.post("/api/admin/referrals/settings")
def admin_referral_settings():
    """Body: {enrollment_open?: bool, pilot_end?: 'YYYY-MM-DD'}. Pausing stops NEW enrollment only; earned commissions stay."""
    problem = require_owner()   # t338: owner check first, then the body
    if problem:
        return problem
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    eo = data.get("enrollment_open")
    if eo is not None and not isinstance(eo, bool):
        return err("enrollment_open must be true or false.")
    end = None
    if data.get("pilot_end"):
        try:
            end = parse_day_bound(str(data["pilot_end"]), end=True)
        except Exception:
            end = None
        if end is None:
            return err("pilot_end must be a date (YYYY-MM-DD).")
        end += 1  # end of that day (TCT)
    conn = db()
    try:
        with conn:
            set_referral_settings(conn, eo, end)
            st = referral_settings(conn, int(time.time()))
    finally:
        conn.close()
    return jsonify({"success": True, "settings": st})


@app.route("/api/admin/referrals/reconciliation", methods=["GET", "POST"])
def admin_referral_reconciliation():
    """Owner-only referral payment reconciliation (read-only)."""
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(referral_reconciliation(conn, int(time.time())))
    finally:
        conn.close()


@app.route("/api/admin/<what>", methods=["GET", "POST"])
def admin_list(what):
    lists = {"claims": lambda c, n: list_claims(c, request.args.get("which", "open")),
             "unmatched": lambda c, n: list_unmatched(c, request.args.get("which", "open")),
             "refunds": lambda c, n: list_refunds(c), "forwards": lambda c, n: list_forwarded(c, "all" if (request.args.get("which") == "all" or str(
                 request.args.get("show_closed", "")).lower() in ("1", "true", "yes")) else request.args.get("which", "open")),
             "overdoses": lambda c, n: list_overdoses(c, 200),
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
        if (flt["requested"] or (what == "unmatched" and request.args.get("status"))) and what in paged:   # t247u: ?status=all
            which = flt.get("which") or ("open" if what in ("claims", "unmatched") else None)
            if what in ("claims", "unmatched"):
                return jsonify(paged[what](conn, now, flt, which=which))
            if what == "policies":   # t456u: Owner Dashboard Policies list hides OompaX's expired policies
                return jsonify(query_policies(conn, now, flt, owner_list=True))
            return jsonify(paged[what](conn, now, flt))
        if what in lists:
            return jsonify(lists[what](conn, now))
        if what == "policies":   # t456u: Owner Dashboard Policies list hides OompaX's expired policies
            return jsonify(query_policies(conn, now, flt, owner_list=True))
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
    problem = _visitor_bearer_only() if name == "visitors" else require_owner()   # t341u: visitors report is Bearer only
    if problem:
        return problem
    now = int(time.time())
    conn = db()
    try:
        try:
            flt = parse_admin_filters(request.args, now=now)
            rep = build_report(conn, name, flt, now)
            if name == "visitors":
                rep["periods"] = visitor_totals(conn, now)
            return jsonify(rep)
        except FilterError as e:
            return err(str(e), 404 if "Unknown report" in str(e) else 400)
    finally:
        conn.close()


@app.route("/api/admin/export/<name>.csv", methods=["GET", "POST"])
def admin_export_csv(name):
    problem = _visitor_bearer_only() if name == "visitors" else require_owner()   # t341u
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
    if action == "price":
        return _admin_action(action_set_claim_price, claim_id, data.get("price"))
    if action in ("reject", "deny"):
        return _admin_action(action_reject_claim, claim_id, data.get("reason"))
    if action == "approve":
        return _admin_action(action_approve_claim, claim_id, data.get("drug"), data.get("payout"), data.get("odx"),
                             data.get("tier"), parse_bool(data.get("force_override")))
    return err("Not found", 404)


@app.post("/api/admin/unmatched/seen")
def admin_unmatched_seen():
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        with conn:
            seen = acknowledge_unmatched(conn, (json_body() or {}).get("upto"))
        return jsonify({"success": True, "message": "New unmatched payments marked as seen.", "unmatched_seen_id": seen})
    finally:
        conn.close()


@app.post("/api/admin/unmatched/<int:item_id>/<action>")
def admin_unmatched_action(item_id, action):
    if action not in ("refunded", "ignored"):
        return err("Not found", 404)
    return _admin_action(_action_unmatched_dashboard, item_id, action, (json_body() or {}).get("note"))


@app.post("/api/admin/forwards/<int:fwd_id>/<action>")
def admin_forward_action(fwd_id, action):
    """OIB-138: owner review of a forwarded event needing attention: duplicate / dismiss / file_claim."""
    if action not in ("duplicate", "dismiss", "file_claim"):
        return err("Not found", 404)
    problem = require_owner()
    if problem:
        return problem
    data = json_body() or {}
    now = int(time.time())
    conn = db()
    try:
        with conn:
            if action == "file_claim":
                ok, msg, code, claim_id, outcome = file_forward_claim(conn, fwd_id, data.get("policy_id"), data.get("note"), now)
            else:
                ok, msg, code = resolve_forward(conn, fwd_id, "duplicate" if action == "duplicate" else "dismissed",
                                                data.get("note"), now)
                claim_id = outcome = None
    finally:
        conn.close()
    if not ok:
        return err(msg, code)
    out = {"success": True, "message": msg}
    if action == "file_claim":
        out.update({"claim_id": claim_id, "outcome": outcome})
    return jsonify(out)


@app.get("/api/admin/unmatched/<int:item_id>/credit-options")
def admin_unmatched_credit_options(item_id):
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        data, error = credit_options(conn, item_id, int(time.time()))
    finally:
        conn.close()
    if error:
        return err(error, 404 if "not found" in error.lower() else 409)
    return jsonify({"success": True, **data})


@app.post("/api/admin/unmatched/<int:item_id>/credit")
def admin_unmatched_credit(item_id):
    problem = require_owner()
    if problem:
        return problem
    data = json_body() or {}
    chosen = data.get("policy_type")
    chosen = str(chosen).strip() if chosen not in (None, "") else None
    r = credit_unmatched_and_snapshot(item_id, data.get("policy_id"), parse_bool(data.get("create")) or bool(chosen),
                                      parse_bool(data.get("confirm")), data.get("note"), "dashboard", chosen)
    if r["ok"]:
        return jsonify({"success": True, "message": r["message"], "policy_id": r["policy_id"], "warnings": r["warnings"]})
    code = 404 if "not found" in r["message"].lower() else 409
    return jsonify({"error": r["message"], "needs_confirm": r["needs_confirm"], "warnings": r["warnings"]}), code


@app.post("/api/admin/refunds/<int:policy_id>/refunded")
def admin_refund_action(policy_id):
    return _admin_action(action_refund_policy, policy_id)


MANUAL_END_DEFAULT_REASON = "Manually ended by owner"
MANUAL_END_REASON_MAX = 200


def action_end_coverage(conn, policy_id, reason, now):
    """t428u: owner ends coverage on an active paid policy now. Returns (ok, message, http_status)."""
    r = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    if r is None:
        return False, "Policy not found.", 404
    if _policy_field(r, "refund_status"):
        return False, f"Policy #{policy_id} was refunded; its coverage cannot be ended.", 400
    if _policy_field(r, "end_reason") == "manual_end":
        return False, f"Coverage on policy #{policy_id} was already ended manually.", 400
    st = status_of(r, now)
    if not r["paid_at"] or st != "active":
        label = status_label_of(r, st, now)
        return False, f"Policy #{policy_id} is not active ({label}); only active policies can be ended.", 400
    if isinstance(reason, (dict, list)):
        return False, "Reason must be text.", 400
    reason = " ".join(str(reason or "").split())[:MANUAL_END_REASON_MAX] or MANUAL_END_DEFAULT_REASON
    end = min(int(r["end_time"]), now) if r["end_time"] else now
    cur = conn.execute("""UPDATE policies SET status = 'expired', end_time = ?, end_reason = 'manual_end', manual_end_reason = ?, manual_ended_at = ?
                          WHERE id = ? AND status IN ('active', 'expired') AND end_reason IS NULL AND end_time > ?""",
                       (end, reason, now, policy_id, now))
    if cur.rowcount != 1:
        return False, f"Policy #{policy_id} is no longer active.", 409
    log.info("Policy %s: coverage ended manually by owner at %s", policy_id, end)
    return True, f"Coverage on policy #{policy_id} ended ({reason}).", 200


# ----------------------------------------------------------------------------- OIB-154: owner manual policy entry (1x-10x)
# The owner can enter a policy of any active type for a player by hand, at a multiplier from 1x to 10x. Public purchase
# paths (registration, payment messages, payment amounts) are unchanged and still only sell each type's public
# multipliers. A manual row stores its multiplier explicitly (policies.multiplier), is flagged owner_manual = 1, and
# otherwise behaves like a normally sold policy: claims, payouts, dose tracking, expiration, P&L, reports and
# underwriting all read the stored multiplier and premium.
MANUAL_POLICY_MAX_MULT = 10
MANUAL_POLICY_NOTE_MAX = 300
MANUAL_POLICY_NAME_MAX = 60
MANUAL_POLICY_START_SLACK = 60   # a start up to 60 s ahead of now counts as "now" (clock differences)
# Energy Stack Protection (stackcat) public ladder: 1x = 4, 2x = 7, 3x = 12 Xanax. Beyond 3x the premium continues at the
# 3x per-multiplier rate (12 / 3 = 4 Xanax per multiplier): 4x = 16, 5x = 20, ... 10x = 40. Public 1x-3x unchanged.
STACKCAT_MANUAL_RATE = 4


def manual_policy_premium(ptype, mult):
    """Default premium (Xanax) of a manual policy of type ptype at multiplier mult (1..10)."""
    cfg = POLICIES[ptype]
    mult = int(mult)
    table = cfg.get("premiums")
    if table and mult in table:
        return int(table[mult])
    if table and ptype == "stackcat":
        return STACKCAT_MANUAL_RATE * mult
    return int(cfg["base"]) * mult


def manual_policy_catalog():
    """Active policy types with their default manual premiums for 1x-10x and the terms a manual row gets."""
    out = []
    for ptype in SELLABLE_TYPES:
        cfg = POLICIES[ptype]
        out.append({
            "policy_type": ptype, "name": policy_display_name(ptype), "message": cfg["message"],
            "public_multipliers": list(cfg["mults"]), "hours": cfg["hours"], "max_claims": cfg["max_claims"],
            "dose_cap": int(cfg.get("dose_cap", 0)), "ecstasy_dose_cap": int(cfg.get("ecstasy_dose_cap", 0)),
            "premiums": {str(m): manual_policy_premium(ptype, m) for m in range(1, MANUAL_POLICY_MAX_MULT + 1)},
        })
    return out


def _manual_whole_number(v):
    """Whole number from an int, an integral float or a digit string; None otherwise (bools rejected)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else None
    if isinstance(v, str) and re.fullmatch(r"[+-]?\d{1,12}", v.strip()):
        return int(v.strip())
    return None


def parse_manual_start(raw):
    """Start time of a manual policy as unix seconds. None / '' = None (caller uses now). Accepts unix seconds, or
    'YYYY-MM-DD HH:MM[:SS]' / ISO text; text without an offset is Torn City Time (UTC). Returns (ts, error)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, None
    if isinstance(raw, bool):
        return None, "Start time must be a date and time (YYYY-MM-DD HH:MM, TCT)."
    if isinstance(raw, (int, float)):
        n = _manual_whole_number(raw)
        if n is None or n <= 0:
            return None, "Start time must be a date and time (YYYY-MM-DD HH:MM, TCT)."
        return n, None
    s = str(raw).strip()
    if re.fullmatch(r"\d{9,12}", s):
        return int(s), None
    txt = s.replace(" ", "T", 1)
    if txt.endswith(("Z", "z")):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(txt)
    except ValueError:
        return None, "Start time must be a date and time (YYYY-MM-DD HH:MM, TCT)."
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp()), None


def customer_visible_multiplier(r):
    """OIB-154: multiplier shown on customer endpoints. An owner-entered manual policy above its type's public maximum
    is returned without a multiplier, so customer views never show a multiplier above the public options."""
    mult = _policy_field(r, "multiplier")
    if _policy_field(r, "owner_manual", 0) and mult is not None:
        public = (POLICIES.get(r["policy_type"]) or {}).get("mults") or [1]
        if int(mult) > max(public):
            return None
    return mult


def create_manual_policy(conn, data, now):
    """Validate and insert an owner-entered policy. Returns (policy_id, error, http_status)."""
    pid = _monitored_player_id(data.get("player_id"))
    if pid is None:
        return None, "Enter the player's Torn ID (numbers only).", 400
    player_id = int(pid)
    ptype = str(data.get("policy_type") or "").strip()
    if ptype not in POLICIES:
        return None, "Choose a policy type.", 400
    if POLICIES[ptype].get("retired") or ptype not in SELLABLE_TYPES:
        return None, f"{policy_display_name(ptype)} is retired and cannot be entered.", 400
    mult = _manual_whole_number(data.get("multiplier"))
    if mult is None or not 1 <= mult <= MANUAL_POLICY_MAX_MULT:
        return None, f"Multiplier must be a whole number from 1 to {MANUAL_POLICY_MAX_MULT}.", 400
    default_premium = manual_policy_premium(ptype, mult)
    raw_premium = data.get("premium")
    if raw_premium is None or (isinstance(raw_premium, str) and not raw_premium.strip()):
        premium = default_premium
    else:
        premium = _manual_whole_number(raw_premium)
        if premium is None or premium < 0 or premium > 100000:
            return None, "Premium must be a whole number of Xanax, 0 or more.", 400
    start, problem = parse_manual_start(data.get("start"))
    if problem:
        return None, problem, 400
    if start is None:
        start = now
    if start > now + MANUAL_POLICY_START_SLACK:
        return None, "Start time cannot be in the future. Leave it blank to start now, or enter a past start.", 400
    start = min(start, now)
    if start < 1262304000:   # 2010-01-01
        return None, "Start time is too far in the past.", 400
    name = data.get("player_name")
    if name is not None and not isinstance(name, str):
        return None, "Player name must be text.", 400
    name = " ".join((name or "").split())[:MANUAL_POLICY_NAME_MAX]
    note = data.get("note")
    if note is not None and not isinstance(note, str):
        return None, "Note must be text.", 400
    note = " ".join((note or "").split())[:MANUAL_POLICY_NOTE_MAX] or None
    odx = data.get("overdose_x")
    if odx is not None and not isinstance(odx, bool):
        return None, "Overdose X must be true or false.", 400
    odx = bool(odx)
    cfg = POLICIES[ptype]
    hours = int(cfg["hours"])
    end = start + hours * 3600
    # Overlap: another paid policy of the same type covering any part of this coverage window.
    clash = conn.execute("""SELECT id FROM policies WHERE player_id = ? AND policy_type = ? AND paid_at IS NOT NULL
                              AND status IN ('active', 'expired', 'replaced', 'claimed') AND COALESCE(end_time, 0) > 0
                              AND paid_at < ? AND end_time > ? ORDER BY id LIMIT 1""",
                         (player_id, ptype, end, start)).fetchone()
    if clash is not None:
        return None, (f"Player {player_id} already has {policy_display_name(ptype)} policy #{clash['id']} covering part of "
                      "that period. Choose another start time or end the existing coverage first."), 409
    if end > now:   # the new policy is in coverage now: apply the normal purchase rules against current coverage
        problem = check_rules(conn, player_id, ptype, now)
        if problem:
            return None, f"Not entered: {problem}", 409
    if not name:
        prev = conn.execute("""SELECT player_name FROM policies WHERE player_id = ? AND COALESCE(player_name, '') != ''
                               ORDER BY id DESC LIMIT 1""", (player_id,)).fetchone()
        name = prev["player_name"] if prev else f"Player {player_id}"
    status = "active" if end > now else "expired"
    cur = conn.execute(
        """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
                                 max_claims, has_overdose_x, status, paid_at, duration_hours, test_mode, faction_id, faction_name,
                                 odx_detected_at, loyalty_disabled, dose_cap, ecstasy_dose_cap, multiplier, tier_ladder,
                                 payout_version, odx_declared, odx_source, owner_manual, manual_note, manual_entered_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?)""",
        (player_id, name, ptype, cfg["message"], premium, premium, now, end,
         cfg["max_claims"], int(odx), status, start, hours,
         int(not cfg.get("loyalty", True)), int(cfg.get("dose_cap", 0)), int(cfg.get("ecstasy_dose_cap", 0)), mult,
         STACKCAT_LADDER_CURRENT if ptype in PAYOUT_TIERS else None, PAYOUT_VERSION_CURRENT.get(ptype),
         "owner" if odx else "none", note, now))
    policy_id = cur.lastrowid
    qualifying, _ = loyalty_at(conn, player_id, start, exclude_policy=policy_id)
    conn.execute("UPDATE policies SET loyalty_tier_at_purchase = ?, qualifying_premium_at_purchase = ? WHERE id = ?",
                 (loyalty_tier_for(qualifying)[0], qualifying, policy_id))
    log.info("Owner entered manual policy %s (%s, %sx, %s Xanax) for player %s", policy_id, ptype, mult, premium, player_id)
    return policy_id, None, 200


@app.route("/api/admin/manual-policy", methods=["GET", "POST"])
def admin_manual_policy():
    """Owner-only: GET lists the active policy types and default manual premiums (1x-10x); POST enters a policy."""
    problem = require_owner()
    if problem:
        return problem
    if request.method == "GET":
        return jsonify({"types": manual_policy_catalog(), "max_multiplier": MANUAL_POLICY_MAX_MULT})
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    now = int(time.time())
    conn = db()
    try:
        with conn:
            policy_id, problem, code = create_manual_policy(conn, data, now)
        if problem:
            return err(problem, code)
        row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
        d = policy_dict(row, now)
        d["expiration_at"] = policy_expiration_at(row)
    finally:
        conn.close()
    try:
        snapshot_after_activation([policy_id])   # official activation baseline for dose tracking and claim checks
    except Exception:
        log.exception("Manual policy baseline snapshot failed")
    return jsonify({"success": True, "policy_id": policy_id, "policy": d,
                    "message": (f"Manual policy #{policy_id} entered: {policy_display_name(d['policy_type'])} "
                                f"{d['multiplier']}x for {d['player_name']} [{d['player_id']}], premium {d['premium']} Xanax, "
                                f"coverage {format_tct(d['paid_at'])} to {format_tct(d['expiration_at'])} TCT.")})


@app.post("/api/admin/policies/<int:policy_id>/end-coverage")
def admin_end_coverage(policy_id):
    problem = require_owner()
    if problem:
        return problem
    data = json_body() or {}
    now = int(time.time())
    conn = db()
    try:
        with conn:
            ok, msg, code = action_end_coverage(conn, policy_id, data.get("reason"), now)
    finally:
        conn.close()
    if not ok:
        return err(msg, code)
    # t432u: immediately run the Happy Jump refund sweep so an eligible manually ended policy is
    # registered in policy_refunds and triggers its Discord alert right away (instead of waiting for the poller).
    hj_refund = None
    try:
        sweep_happy_jump_refunds(now=now, actor="owner")
        conn = db()
        try:
            r = conn.execute("SELECT id, amount_xanax, status FROM policy_refunds WHERE policy_id = ?", (policy_id,)).fetchone()
            if r is not None and r["status"] == "eligible":
                hj_refund = dict(r)
        finally:
            conn.close()
    except Exception:
        log.exception("Happy Jump refund sweep after end-coverage failed")
    out = {"success": True, "message": msg, "hj_refund_queued": bool(hj_refund)}
    if hj_refund:
        out["hj_refund_id"] = hj_refund["id"]
        out["hj_refund_xanax"] = hj_refund["amount_xanax"]
        out["message"] = f"{msg} Happy Jump refund #{hj_refund['id']} queued ({hj_refund['amount_xanax']} Xanax)."
    return jsonify(out)


@app.post("/api/admin/check-now")
def admin_check_now():
    problem = require_owner()
    if problem:
        return problem
    activated = poll_once(blocking=False, overdoses=False)
    threading.Thread(target=poll_overdoses, daemon=True).start()
    return jsonify({"success": True, "activated": activated,
                    "message": "Payment check done; overdose check started."})


# t198u: customer data endpoints (policy history, loyalty status) require authentication inside the handler.
AUTH_REQUIRED_MESSAGE = "Authentication required. Validate your Custom API Key and try again."
AUTH_FORBIDDEN_MESSAGE = "You can only view your own policies."
AUTH_UNAVAILABLE_MESSAGE = "Could not verify your Custom API Key right now. Please try again shortly."


def authorize_player_request(requested_pid):
    """Auth for customer-scoped data. Accepts either
      - the owner's signed session token (Authorization: Bearer ...; HMAC checked with
        hmac.compare_digest in verify_admin_token, same as every owner route), or
      - a Torn API key in the JSON body (`api_key`), verified server-side with torn_user (the same check as
        /api/validate-key: Public keys accepted since t222u, player id read from Torn). The key's player must be the requested
        player, or the owner. Keys are never read from the query string, never stored and never logged.
    `requested_pid` None = the player comes from the key alone. Returns (player_id, None) or (None, error response)."""
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""   # t338: Bearer only (X-Admin-Token retired)
    if token:
        if verify_admin_token(token) and requested_pid is not None:
            return requested_pid, None
        return None, err(AUTH_REQUIRED_MESSAGE, 401)
    data = json_body() or {}
    key = data.get("api_key")
    if not isinstance(key, str) or not key.strip():
        return None, err(AUTH_REQUIRED_MESSAGE, 401)
    try:
        ku = torn_user(key.strip())
        key_pid = ku[0]
    except KeyAccessError as e:
        if torn_error_status(e) >= 500:
            return None, err(AUTH_UNAVAILABLE_MESSAGE, 503)
        return None, err(AUTH_REQUIRED_MESSAGE, 401 if torn_error_status(e) < 403 else 403)
    except TornError:
        return None, err(AUTH_UNAVAILABLE_MESSAGE, 503)
    if requested_pid is None or key_pid == requested_pid:
        return key_pid, None
    if key_pid == OWNER_ID and user_access(ku)[0] != "public":  # t222u: a Public owner key only reaches the owner's own data
        return requested_pid, None
    log.warning("Refused customer data request: key for player %s asked for player %s", key_pid, requested_pid)
    return None, err(AUTH_FORBIDDEN_MESSAGE, 403)


def _requested_player(player_id):
    """Player id from the URL (None if the route has none). Returns (pid, error)."""
    if player_id is None:
        return None, None
    pid = to_int(player_id)
    if pid is None or pid <= 0:
        return None, err("Invalid player_id.", 400)
    return pid, None


@app.before_request
def _expire_policies_on_access():
    """t202u: before any API endpoint reads policies, persist expiry of anything whose coverage has ended."""
    if request.method != "OPTIONS" and request.path.startswith("/api/"):
        ensure_policies_expired()


@app.route("/api/loyalty", methods=["POST"])
@app.route("/api/loyalty/<player_id>", methods=["GET", "POST"])
def loyalty(player_id=None):
    """Body: {api_key} (the player's own key, or the owner's), or an owner session token. Loyalty status of the
    authenticated player. 401 without credentials, 403 for another player's key."""
    pid, problem = _requested_player(player_id)
    if problem:
        return problem
    pid, problem = authorize_player_request(pid)
    if problem:
        return problem
    return jsonify(loyalty_payload(pid))


def loyalty_payload(pid):
    conn = db()
    qualifying, bonus = loyalty_at(conn, pid, int(time.time()))
    conn.close()
    nxt = loyalty_next_tier(qualifying)
    return {"qualifying_premium_90d": qualifying, "tier": loyalty_tier_for(qualifying)[0], "bonus_xanax": bonus,
            "next_tier": nxt[0] if nxt else None, "next_tier_needs": nxt[1] if nxt else None,
            "window_days": LOYALTY_WINDOW_DAYS,
            "tiers": [{"name": LOYALTY_BASE_NAME, "min_premium": 0, "bonus_xanax": 0}] +
                     [{"name": n, "min_premium": need, "bonus_xanax": b} for need, b, n in reversed(LOYALTY_TIERS)]}


LOYALTY_NEEDS_KEY_MESSAGE = "Validate your Public or Custom API Key to check your loyalty status."


@app.post("/api/loyalty/progress")
def loyalty_progress():
    """t281u: loyalty status needs a validated API key. Body: {api_key} (Public or Custom, or any accepted level).
    The player is the key's owner as returned by Torn. A player ID alone is rejected. The key is never stored or logged.
    (Was t258u: bonus progress by player ID for keyless customers.)"""
    data = json_body() or {}
    key = data.get("api_key")
    if not isinstance(key, str) or not key.strip():
        return err(LOYALTY_NEEDS_KEY_MESSAGE, 401)
    try:
        ku = torn_user(key.strip())
    except TornError as e:
        return err(str(e), torn_error_status(e))
    return jsonify(loyalty_payload(ku[0]))


@app.route("/api/history", methods=["POST"])
@app.route("/api/history/<player_id>", methods=["GET", "POST"])
def history(player_id=None):
    """Bare JSON array (the page uses history.length / history.map). Newest first.
    t198u: requires the player's own Torn key in the POST body ({api_key}), the owner's key, or an owner session token.
    401 without credentials, 403 for another player's key."""
    pid, problem = _requested_player(player_id)
    if problem:
        return problem
    pid, problem = authorize_player_request(pid)
    if problem:
        return problem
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
        # t204u: registrations that were never paid and are older than 24h are hidden from the customer's history
        if r["paid_at"] is None and (r["status"] == "unpaid" or
                                     (r["status"] == "pending" and now >= r["created_at"] + PENDING_TTL)):
            continue
        st = status_of(r, now)
        out.append({
            "id": r["id"], "policy_type": r["policy_type"], "message": r["message"],
            "premium": r["premium"], "xanax_sent": r["xanax_sent"],
            "created_at": r["created_at"], "paid_at": r["paid_at"], "end_time": r["end_time"] or None,
            "max_claims": r["max_claims"], "claims_used": r["claims_used"],
            "has_overdose_x": bool(r["has_overdose_x"]),
            "status": st, "status_label": _customer_status_label(r, st, now), "note": rename_policy_display(r["note"]),
            "active": int(st == "active"), "claimable": int(bool(claimable(r, now))),
            **_customer_dose_fields(r, now),
            "multiplier": customer_visible_multiplier(r),   # t339u: Renew pre-selects the same coverage (priced today)
            **renewal_info(r, st, now, rows),
        })
    return jsonify(out)


# t423u: public coverage lookup by Torn ID (customer-side "Check your coverage" box). Read-only; returns only
# safe coverage fields (no player name, keys, notes, test flags or internal ids).
COVERAGE_LOOKUP_RECENT = 48 * 3600   # recently ended policies are shown only when nothing is active or pending


def coverage_payout_terms(conn, r, now):
    """Customer-facing claim payout terms for one policy row, from its own stored terms (payout version / tier ladder,
    multiplier, loyalty bonus as of now). Only drug, tier and the Standard / Overdose X Xanax amounts are returned."""
    ptype = r["policy_type"]
    out = []
    try:
        tiers = tier_ladder_for(r) if ptype in PAYOUT_TIERS else None
        for drug in sorted(POLICY_DRUGS.get(ptype, ()), key=lambda d: (d != "xanax", d)):
            for tier in (range(1, len(tiers) + 1) if tiers else [None]):
                _, bd = calc_payout(conn, r, drug, now, odx=False, tier=tier)
                item = {"drug": drug, "standard": int(bd["standard_total"]), "odx": int(bd["odx_total"])}
                if tiers:
                    item["tier"] = tier
                out.append(item)
    except Exception:
        return []
    return out


@app.route("/api/coverage/<torn_id>", methods=["GET"])
def coverage_lookup(torn_id):
    raw = str(torn_id or "").strip()
    if not re.fullmatch(r"[0-9]{1,10}", raw) or int(raw) <= 0:
        return jsonify({"error": "Please enter a valid Torn ID (numbers only)."}), 400
    pid = int(raw)
    now = int(time.time())
    conn = db()
    try:
        rows = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND test_mode = 0 AND refund_status IS NULL
                               ORDER BY id DESC""", (pid,)).fetchall()
        active, pending, ended = [], [], []
        for r in rows:
            st = status_of(r, now)
            mult = _policy_field(r, "multiplier") or policy_multiplier(r["policy_type"], r["premium"]) or 1
            if _policy_field(r, "owner_manual", 0) and int(mult) > max(POLICIES[r["policy_type"]]["mults"]):
                mult = None   # OIB-154: customer lookup does not show manual multipliers above the public maximum
            base = {"policy": policy_display_name(r["policy_type"]), "multiplier": None if mult is None else int(mult),
                    "status": st, "claims_used": int(r["claims_used"] or 0), "max_claims": int(r["max_claims"] or 0)}
            if st == "active" and r["paid_at"]:
                cap, used, left = dose_info(r)
                if r["policy_type"] == "fulljump":   # t425u: Happy Jump caps are back-end only
                    cap, used, left = None, None, None
                active.append(dict(base, status_label="Active", starts_at=r["paid_at"], ends_at=r["end_time"],
                                   claims_left=max(0, base["max_claims"] - base["claims_used"]),
                                   dose_cap=cap, doses_used=used, doses_remaining=left,
                                   payouts=coverage_payout_terms(conn, r, now)))
            elif st == "pending" and not r["paid_at"]:
                pending.append(dict(base, status_label="Pending payment", registered_at=r["created_at"],
                                    pay_by=int(r["created_at"]) + PENDING_TTL, premium=int(r["premium"] or 0)))
            elif r["paid_at"] and st in ("expired", "claimed") and r["end_time"] and now - int(r["end_time"]) <= COVERAGE_LOOKUP_RECENT:
                ended.append(dict(base, status_label=_customer_status_label(r, st, now), ends_at=r["end_time"]))
    finally:
        conn.close()
    recent = [] if (active or pending) else ended[:3]
    return jsonify({"torn_id": pid, "now": now, "active": active, "pending": pending, "recent": recent,
                    "covered": bool(active)})


@app.post("/api/validate-key")
def validate_key():
    """Body: {api_key}. Checks the key's access level and verifies it with Torn (Public keys are accepted since t222u).
    Returns {success, player_id, name, has_overdose_x, key_access, odx_auto_detect, odx_declarable}: has_overdose_x is the
    DETECTED perk (always false when the key cannot read perks); odx_auto_detect says whether perks could be read, and
    odx_declarable whether the buyer may tick "I have Overdose X" instead. The raw key is never stored or logged."""
    data = json_body()
    if data is None or not data.get("api_key"):
        return err("api_key is required.")
    try:
        ku = torn_user(data.get("api_key"))  # checks the key's access level first
        player_id, name, odx, _faction = ku
    except TornError as e:
        return err(str(e), torn_error_status(e))
    access, perks_read = user_access(ku)
    out = {"success": True, "player_id": player_id, "name": name, "has_overdose_x": bool(odx),
           "key_access": access, "odx_auto_detect": perks_read, "odx_declarable": odx_declarable_for(ku),
           # t273u: "public" = Public API Key; anything higher (custom / minimal / limited / full) is shown as a Custom API Key
           "key_kind": "public" if access == "public" else "custom"}
    ref = data.get("ref")
    if ref:  # t172u: referral link, recorded against the VERIFIED player id above (never a client-sent id)
        conn = db()
        try:
            with conn:
                status, message = attribute_referral(conn, player_id, ref, int(time.time()))
        finally:
            conn.close()
        out["referral"] = {"status": status, "message": message}
    return jsonify(out)


@app.post("/api/referral/me")
def referral_me():
    """Body: {api_key}. The verified player's own referral dashboard data (link code, counts, commissions, payouts).
    The key is checked with Torn and never stored; no other player's data is returned."""
    data = json_body()
    if data is None or not data.get("api_key"):
        return err("api_key is required.")
    try:
        player_id, _name, *_ = torn_user(data.get("api_key"))
    except TornError as e:
        return err(str(e), torn_error_status(e))
    now = int(time.time())
    conn = db()
    try:
        with conn:
            referral_sweep(conn, now)
            info = customer_referral_info(conn, player_id, now)
    finally:
        conn.close()
    return jsonify(info)


@app.post("/api/referral/dashboard")
def referral_dashboard():
    """t175u. Body: {api_key}. The verified player's own dashboard JSON (playerId, referringCustomer, referredCustomer).
    Customer-scoped: nothing about any other player is returned. The key is checked with Torn and never stored."""
    data = json_body()
    if data is None or not data.get("api_key"):
        return err("api_key is required.")
    try:
        player_id, _name, *_ = torn_user(data.get("api_key"))
    except TornError as e:
        return err(str(e), torn_error_status(e))
    now = int(time.time())
    conn = db()
    try:
        with conn:
            referral_sweep(conn, now)
            out = referral_dashboard_data(conn, player_id, now)
    finally:
        conn.close()
    return jsonify(out)


# ----------------------------------------------------------------------------- keyless customers (t258u)
KEYLESS_NEEDS_KEY_MESSAGE = ("A Custom API Key is needed for the Overdose X benefit, and the referral program needs a "
                            "Public or Custom API Key. Validate your API Key, or buy without one.")
PUBLIC_ODX_DECLARE_MESSAGE = "Overdose X requires a Custom API Key. Standard payouts apply with a Public API Key."
KEYLESS_LOOKUP_FAILED = "Could not check that player ID with Torn right now. Please try again shortly."
KEYLESS_UNKNOWN_PLAYER = "That Torn player ID was not found. Check the ID and try again."


def lookup_player_public(player_id):
    """t258u: public name + faction of a player id, read with the owner key (v2 /user/{id}/profile, v1 profile fallback).
    Returns (name, (faction_id, faction_name)). Raises TornError. No customer key is involved."""
    key = load_owner_key()
    if not key:
        raise TornError(KEYLESS_LOOKUP_FAILED)
    data = None
    try:
        data = torn_request(f"{TORN_V2}/user/{int(player_id)}/profile", {}, key, owner_budget=True, budget_timeout=3)
    except TornError as e:
        if "incorrect id" in str(e).lower() or "not found" in str(e).lower():
            raise TornError(KEYLESS_UNKNOWN_PLAYER)
        try:
            data = torn_request(f"{TORN_V1}/user/{int(player_id)}", {"selections": "profile"}, key,
                                owner_budget=True, budget_timeout=3)
        except TornError as e2:
            if "incorrect id" in str(e2).lower() or "not found" in str(e2).lower():
                raise TornError(KEYLESS_UNKNOWN_PLAYER)
            raise TornError(KEYLESS_LOOKUP_FAILED) from e
    prof = data.get("profile") if isinstance(data, dict) and isinstance(data.get("profile"), dict) else data
    name = (prof or {}).get("name") if isinstance(prof, dict) else None
    pid = to_int((prof or {}).get("id") or (prof or {}).get("player_id")) if isinstance(prof, dict) else None
    if not name or (pid is not None and pid != int(player_id)):
        raise TornError(KEYLESS_UNKNOWN_PLAYER)
    fid, fname = parse_faction(data)
    return str(name)[:60], (fid, fname)


@app.post("/api/register")
def register():
    """Create a policy. Normal players: status 'pending' until the Xanax payment is seen.
    OompaX with test_mode: instantly active (Test Purchase)."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    policy_type = data.get("policy_type")
    cfg = POLICIES.get(policy_type)
    if cfg is None or cfg.get("retired"):
        return err(f"{'This policy is no longer sold' if cfg else 'Unknown policy type'}. "
                   f"Valid: {', '.join(SELLABLE_TYPES)}.")
    _sent_msg = str(data.get("message", ""))
    # t392u: any combination of upper/lower case is accepted (and the old alias "OD FULL" for Happy Jump).
    if not message_matches_policy(_sent_msg, policy_type):
        return err(f"Wrong message. Required message: {cfg['message']}")
    premium = to_int(data.get("premium"))
    allowed = [p for _, p in premium_options(cfg)]
    if premium not in allowed:
        return err(f"Invalid Xanax amount for {policy_type}. Allowed: {', '.join(map(str, allowed))}.")
    if "xanax_sent" in data and to_int(data.get("xanax_sent")) != premium:
        return err("xanax_sent must equal premium.")
    player_id = to_int(data.get("player_id"))
    if player_id is None or player_id <= 0:
        return err("Invalid player_id.")
    test_mode = bool(data.get("test_mode")) and player_id == OWNER_ID
    # t258u: per-player limit before any owner-key lookup (the later check below stays for the keyed path)
    if not str(data.get("api_key") or "").strip():
        limited = rate_limit_player("register", player_id)
        if limited:
            return limited
    conn = db()
    sales_open, pause_message = get_sales(conn)
    conn.close()
    if not sales_open and not test_mode:  # owner's Test Purchase still works while paused
        return err(pause_message, 503)
    keyless = not str(data.get("api_key") or "").strip()   # t258u: buy with the player ID alone (Standard payouts)
    if keyless:
        if parse_bool(data.get("odx_declared")) or data.get("ref") or test_mode:
            return err(KEYLESS_NEEDS_KEY_MESSAGE, 400)
        try:
            name, faction = lookup_player_public(player_id)
        except TornError as e:
            msg = str(e)
            return err(msg if msg in (KEYLESS_UNKNOWN_PLAYER, KEYLESS_LOOKUP_FAILED) else KEYLESS_LOOKUP_FAILED,
                       404 if msg == KEYLESS_UNKNOWN_PLAYER else 503)
        ku = None
        odx_detected = False
        access, perks_read = "keyless", False
    else:
        try:
            ku = torn_user(data.get("api_key"))  # raw key is never stored
            key_player, name, odx_detected, faction = ku
        except TornError as e:
            return err(str(e), torn_error_status(e))
        if key_player != player_id:
            return err("Custom API Key does not belong to this player.", 403)
        access, perks_read = user_access(ku)
        if parse_bool(data.get("odx_declared")) and access == "public":   # t273u: Overdose X can only be declared with a Custom key
            return err(PUBLIC_ODX_DECLARE_MESSAGE, 400)
        if test_mode and access == "public":  # t222u: the owner's instant-active Test Purchase needs a Minimal+ key like every owner action
            return err(OWNER_PUBLIC_KEY_MESSAGE, 403)
    # t222u: effective Overdose X = detected from the key's perks OR declared by the buyer. A declaration is only accepted when the
    # key could not show perks (Public / Custom without perks / perks read skipped). When perks were read, they decide: a
    # declaration is ignored if the perk was detected anyway, and refused if the key shows no perk.
    declared = parse_bool(data.get("odx_declared"))
    if declared and perks_read and not odx_detected:
        return err(ODX_DECLARE_REFUSED_MESSAGE, 400)
    declared = bool(declared and not perks_read and odx_declarable_for(ku))   # t273u: never declared from a Public key
    odx = bool(odx_detected or declared)
    odx_source = "detected" if odx_detected else ("declared" if declared else "none")
    if not keyless:
        limited = rate_limit_player("register", player_id)  # t203u: before the owner-key purchase snapshot
        if limited:
            return limited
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
                                         test_mode, faction_id, faction_name, odx_detected_at, loyalty_disabled, dose_cap, ecstasy_dose_cap, multiplier, tier_ladder, payout_version,
                                         odx_declared, odx_source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (player_id, name, policy_type, cfg["message"], premium, premium, now,
                 cfg["max_claims"], int(odx), cfg["hours"], int(test_mode),
                 fac_id, fac_name, now if odx_detected else None, int(not cfg.get("loyalty", True)), int(cfg.get("dose_cap", 0)), int(cfg.get("ecstasy_dose_cap", 0)),
                 _registered_multiplier(policy_type, premium),
                 STACKCAT_LADDER_CURRENT if policy_type in PAYOUT_TIERS else None,
                 PAYOUT_VERSION_CURRENT.get(policy_type), int(declared), odx_source))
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
                    "has_overdose_x": odx, "odx_source": odx_source, "odx_declared": declared, "end_time": row["end_time"] or None, "max_claims": cfg["max_claims"],
                    "dose_cap": None if policy_type == "fulljump" else cfg.get("dose_cap")})


def _norm_event_text(t):
    return re.sub(r"\s+", " ", str(t or "")).strip().lower()


def _claims_same_overdose(a, b, text=True):
    """t327u: True when two claim rows (same player) are for the same overdose: same detected overdose counter, overdose
    times within CLAIM_CLOCK_SLACK (or one inside the other's detection window), or, when neither has a time, the same
    pasted event text."""
    if a["player_id"] != b["player_id"]:
        return False
    if a["od_count"] is not None and b["od_count"] is not None:
        return a["od_count"] == b["od_count"]
    def span(r):
        hi = r["od_time"]
        lo = r["window_start"] if r["window_start"] is not None else hi
        return lo, hi
    (alo, ahi), (blo, bhi) = span(a), span(b)
    if ahi is not None and bhi is not None:
        return alo - CLAIM_CLOCK_SLACK <= bhi and blo - CLAIM_CLOCK_SLACK <= ahi
    if ahi is None and bhi is None and text:
        ta = {_norm_event_text(a["event_text"]), _norm_event_text(a["manual_text"])} - {""}
        tb = {_norm_event_text(b["event_text"]), _norm_event_text(b["manual_text"])} - {""}
        return bool(ta & tb)
    return False


def _same_text_claim(conn, player_id, event_text):
    """t327u: a live claim by this player (any policy) with no overdose time and the same pasted event text."""
    want = _norm_event_text(event_text[:5000])
    if not want:
        return None
    for r in conn.execute("""SELECT * FROM claims WHERE player_id = ? AND status != 'rejected' AND od_time IS NULL
                             ORDER BY id""", (player_id,)):
        if want in (_norm_event_text(r["event_text"]), _norm_event_text(r["manual_text"])):
            return r
    return None


def find_duplicate_claims(conn):
    """t327u: read-only. Groups of live (not denied) claims that look like the same overdose for the same player."""
    rows = conn.execute("SELECT * FROM claims WHERE status != 'rejected' ORDER BY player_id, id").fetchall()
    by_player = collections.defaultdict(list)
    for r in rows:
        by_player[r["player_id"]].append(r)
    groups = []
    for pid, rs in by_player.items():
        seen = set()
        for i, a in enumerate(rs):
            if a["id"] in seen:
                continue
            grp = [a]
            for b in rs[i + 1:]:
                if b["id"] not in seen and any(_claims_same_overdose(x, b) for x in grp):
                    grp.append(b)
            if len(grp) > 1:
                seen.update(x["id"] for x in grp)
                groups.append(grp)
    return groups


def file_manual_claim(conn, policy, event_text, now, stats=None, fetch_error=None, faction=None, faction_error=None,
                      source="manual", assess_at=None):
    """Core of POST /api/claim/manual. Call inside a transaction. Returns
    ('already', claim_id, message) | ('ok', claim_id, message) | ('error', message, http_status).

    `now` and `stats` are injectable so tests can use the real November 2026 event strings.
    t327u: takes the database write lock first (BEGIN IMMEDIATE), so concurrent submissions of the same overdose are
    checked and filed one at a time, and re-reads the policy row inside that lock.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    fresh = conn.execute("SELECT * FROM policies WHERE id = ?", (policy["id"],)).fetchone()
    if fresh is not None:
        policy = fresh
    fmt_problem = check_events_format(event_text)   # t269u: Events-page entry only, not the Log
    if fmt_problem:
        return "error", fmt_problem, 400
    events = parse_overdose_events(event_text)
    if not events:
        return "error", NOT_AN_OD_EVENT, 400
    parsed = choose_overdose_event(events, policy, now)
    # t276u/t327u: the same overdose already filed by hand (paste, Claim Bot with or without a key, or a forward) on this
    # policy is never filed twice, whatever the source.
    prior = find_filed_same_overdose(conn, policy, parsed)
    if prior:
        return ("already", prior["id"], f"Claim #{prior['id']} for this overdose was already filed.")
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
    other = find_claim_on_other_policy(conn, policy, parsed)
    if other:
        return ("error", f"This overdose already has claim #{other['id']} on another of your policies "
                "(one overdose is only paid once).", 409)
    same = _player_claim_same_overdose(conn, policy["player_id"], parsed)   # t327u: any other live claim for this overdose
    if same:
        return ("already", same["id"], f"Claim #{same['id']} for this overdose was already filed.")
    if not parsed.get("od_time"):   # t327u: no time in the paste: the identical paste is not filed twice
        same = _same_text_claim(conn, policy["player_id"], event_text)
        if same:
            return ("already", same["id"], f"Claim #{same['id']} was already filed with this exact event. If this is a "
                    "different overdose, paste the time-stamped overdose event from your Events page.")
    ok, problem = assess_manual_claim(policy, parsed, assess_at or now)   # t276u: forwards are judged at the forward time
    if not ok:
        return "error", problem, 409
    if not claimable(policy, now):
        return "error", "This policy is not active or has no claims left.", 409
    drug = parsed.get("drug") or ("xanax" if policy["policy_type"] in XANAX_TYPES else policy["policy_type"])
    display = DRUG_DISPLAY.get(drug, parsed.get("item") or drug)
    label = "Forwarded claim" if source == "forward" else "Manual claim"
    if parsed.get("od_time"):
        note = f"{label}: overdose on {display} at {format_tct(parsed['od_time'])} TCT."
    else:
        note = f"{label}: overdose on {display} (no time in the pasted event)."
        if policy["end_time"] and policy["end_time"] <= now:
            note += " Filed after coverage ended."
    # Loyalty is judged at claim time (when the claim is filed), the same moment automatic detection and owner
    # approval use, so a manual / forwarded / Claim Bot claim gets the same loyalty bonus as an automatic one.
    at = now
    payout, breakdown = calc_payout(conn, policy, drug, at)
    # Confirm only when counters support the claim AND the event has a time inside coverage.
    # No timestamp: still saved, but as needs_review (the time cannot be verified).
    # Counters that don't support the claim, or a failed fetch: also needs_review. Never auto-pay.
    verdict, info = verify_claim_counters(conn, policy, drug, now, stats=stats, fetch_error=fetch_error)
    if policy["policy_type"] in PAYOUT_TIERS:
        payout, breakdown = calc_payout(conn, policy, drug, at, tier=info.get("tier"))
        read_at = (info.get("current") or {}).get("checked_at") or now
        if verdict == "confirmed" and parsed.get("od_time") and read_at - parsed["od_time"] > TIER_MANUAL_MAX_GAP:
            info = dict(info)
            verdict = info["verdict"] = "unconfirmed"
            info["reason"] = ((info.get("reason") or "") + f"; counters were read {(read_at - parsed['od_time']) // 60} min "
                              "after the overdose, so the tier may include later Xanax")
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
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (policy["id"], policy["player_id"], event_text[:5000], status, now, source, drug, parsed.get("od_time"),
         payout, json.dumps(breakdown), note, verdict, json.dumps(info)))
    conn.execute("UPDATE policies SET claims_used = claims_used + 1 WHERE id = ?", (policy["id"],))
    stamp_claim(conn, cur.lastrowid)
    if source != "forward":
        notify_claim(conn, cur.lastrowid)   # t290u: sent after commit
    else:   # t293u: a forwarded event files this claim; one combined alert is sent when the forward is recorded
        conn.__dict__.setdefault("_notify_defer_claims", set()).add(cur.lastrowid)
    return "ok", cur.lastrowid, f"Claim #{cur.lastrowid} submitted. Payouts are sent within 8 hours."


CLAIM_PASTE_REVIEW = "Your overdose event was received and is waiting for review."


def claim_paste_candidates(conn, od, t):
    """Anonymous Claim Bot paste (no key, no player ID, no policy ID): paid policies that can be tied to this overdose.
    A policy is a candidate only when auto-detection (owner key) recorded an overdose for its holder in a detection
    window that contains the pasted time (+/- CLAIM_CLOCK_SLACK), the policy covered that time, it covers the drug, and
    it is the holder's own paid policy. Returns a list of (policy_row, overdose_row)."""
    drug = od.get("drug")
    ods = conn.execute("""SELECT * FROM overdoses WHERE window_start - ? <= ? AND ? <= window_end + ? ORDER BY id""",
                       (CLAIM_CLOCK_SLACK, t, t, CLAIM_CLOCK_SLACK)).fetchall()
    out, seen = [], set()
    for o in ods:
        if drug and o["drug"] and o["drug"] != drug:
            continue
        if o["policy_id"]:
            pols = conn.execute("SELECT * FROM policies WHERE id = ?", (o["policy_id"],)).fetchall()
        else:
            pols = _forward_policies(conn, o["player_id"], drug, t)[2]
        for p in pols:
            if p["id"] in seen or p["player_id"] != o["player_id"] or p["paid_at"] is None:
                continue
            if p["status"] not in ("active", "expired", "claimed") or not in_coverage(p, t):
                continue
            if drug and drug not in POLICY_DRUGS.get(p["policy_type"], set()):
                continue
            seen.add(p["id"])
            out.append((p, o))
    return out


def claim_paste_review(conn, event_text, od, t, reason, now, candidates=()):
    """Store an anonymous paste that cannot be tied to exactly one policy, for the owner to review (shown in the
    dashboard's 'Forwarded events needing attention' list, with the usual owner notification). No claim slot is used."""
    ids = ", ".join(f"#{p['id']} ({p['player_name'] or '?'} [{p['player_id']}])" for p, _ in candidates)
    if ids:
        reason += f" Candidates: {ids}."
    eid = "claimbot-paste-" + hashlib.sha256(re.sub(r"\s+", " ", event_text).strip().encode("utf-8")).hexdigest()[:24]
    prior = conn.execute("SELECT id FROM forwarded_events WHERE event_id = ?", (eid,)).fetchone()
    if prior:
        return jsonify({"success": True, "review_id": prior["id"], "already_filed": True,
                        "message": "This overdose event was already received and is waiting for review."})
    with conn:
        conn.execute("""INSERT OR IGNORE INTO forwarded_events (event_id, sender_id, sender_name, event_time, od_time, drug,
                                raw_text, outcome, reason, claim_id, policy_id, created_at)
                        VALUES (?, NULL, ?, ?, ?, ?, ?, 'needs_review', ?, NULL, NULL, ?)""",
                     (eid, "Claim Bot paste (no player ID)", now, t, od.get("drug"), event_text[:2000], reason[:1000], now))
        rid = conn.execute("SELECT id FROM forwarded_events WHERE event_id = ?", (eid,)).fetchone()["id"]
        notify_forward(conn, eid, "needs_review")   # the usual owner alert, sent after commit
    notify_wait()
    return jsonify({"success": True, "review_id": rid, "needs_review": True, "message": CLAIM_PASTE_REVIEW})


def anonymous_claim(data):
    """POST /api/claim/manual with no key, no player ID and no policy ID (the Claim Bot form no longer asks for an ID)."""
    event_text = str(data.get("event_text") or "").strip()
    if not event_text:
        return err("Please paste your overdose event.")
    fmt_problem = check_events_format(event_text)
    if fmt_problem:
        return err(fmt_problem)
    events = parse_overdose_events(event_text)
    if not events:
        return err(NOT_AN_OD_EVENT)
    now = int(time.time())
    od = choose_overdose_event(events, None, now)
    t = od.get("od_time")
    if t is None:
        return err("No time was found in your pasted event, so it could not be matched. "
                   "Paste the time-stamped overdose event from your Events page.")
    conn = db()
    try:
        cands = claim_paste_candidates(conn, od, t)
        if len(cands) != 1:
            reason = ("Claim Bot paste without a player ID: " + ("no policy could be tied to this overdose automatically."
                      if not cands else f"{len(cands)} policies could match this overdose."))
            return claim_paste_review(conn, event_text, od, t, reason, now, cands)
        row = cands[0][0]
        policy_id, player_id = row["id"], row["player_id"]
        if row["end_time"] and now > row["end_time"] + CLAIM_GRACE:
            return claim_paste_review(conn, event_text, od, t, "Claim Bot paste without a player ID: the matching policy "
                                      f"#{policy_id} ended more than 24 hours ago.", now, cands)
        if conn.execute("SELECT 1 FROM claims WHERE policy_id = ? AND status = 'needs_review' LIMIT 1", (policy_id,)).fetchone():
            return claim_paste_review(conn, event_text, od, t, "Claim Bot paste without a player ID: a claim on the matching "
                                      f"policy #{policy_id} is already waiting for review.", now, cands)
        stats, fetch_error = read_fresh_stats(player_id, now)
        prefetch_player_faction(player_id, now)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            kind, a, b = file_manual_claim(conn, row, event_text, now, stats=stats, fetch_error=fetch_error)
    finally:
        conn.close()
    if kind == "error":
        return err(a, b)
    if kind == "already":
        return jsonify({"success": True, "claim_id": a, "already_filed": True, "message": b})
    return jsonify({"success": True, "claim_id": a, "message": b})


@app.post("/api/claim/manual")
def manual_claim():
    """Body: {api_key, policy_id, event_text}. The paste must be a Torn overdose event.
    Parsed drug, time and payout are stored for the owner; counters are checked against the
    purchase baseline. Already auto-filed overdoses are linked, not double-counted."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    raw_policy_id = data.get("policy_id")
    policy_id = to_int(raw_policy_id)
    # t287u: keyless Claim Bot claims may leave the policy ID out; the policy is then matched like a forward.
    policy_blank = raw_policy_id is None or (isinstance(raw_policy_id, str) and not raw_policy_id.strip())
    keyless = not str(data.get("api_key") or "").strip()   # t258u: Claim Bot without a key (player ID, policy ID optional)
    _blank = lambda v: v is None or (isinstance(v, str) and not v.strip())
    if keyless and _blank(data.get("player_id")) and policy_blank:   # anonymous paste: no key, no player ID, no policy ID
        return anonymous_claim(data)
    auto_match = keyless and policy_blank
    if policy_id is None and not auto_match:
        return err("Please select an active policy.")
    event_text = str(data.get("event_text") or "").strip()
    if not event_text:
        return err("Please paste your overdose event.")
    if keyless:
        player_id = to_int(data.get("player_id"))
        if player_id is None or player_id <= 0:
            return err("Please enter your Torn player ID.")
        limited = rate_limit_player("claim", player_id)
        if limited:
            return limited
    else:
        try:
            player_id, _, *_ = torn_user(data.get("api_key"))
        except TornError as e:
            return err(str(e), torn_error_status(e))
        limited = rate_limit_player("claim", player_id)  # t203u: before the owner-key counter fetch
        if limited:
            return limited

    now = int(time.time())
    conn = db()
    try:
        others = []
        if auto_match:
            picked = match_keyless_policy(conn, player_id, event_text, now)
            if picked[0] == "error":
                return err(picked[1], picked[2])
            if picked[0] == "already":
                return jsonify({"success": True, "claim_id": picked[1], "already_filed": True, "message": picked[2]})
            row, others = picked[1], picked[2]
            policy_id = row["id"]
        else:
            row = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
        if row is None or row["player_id"] != player_id:
            return err("Policy not found for this player.", 404)
        if keyless:
            # t258u: a keyless claim is only for that player's own policy that is (or recently was) covered, and never
            # creates a second open review for the same policy.
            if row["paid_at"] is None or row["status"] not in ("active", "expired", "claimed"):
                return err("This policy is not active for this player.", 409)
            if row["end_time"] and now > row["end_time"] + CLAIM_GRACE:
                return err("This policy is no longer open for manual claims.", 409)   # OIB-140: no customer-facing 24h post-expiration wording
            if conn.execute("SELECT 1 FROM claims WHERE policy_id = ? AND status = 'needs_review' LIMIT 1",
                            (policy_id,)).fetchone():
                return err("A claim on this policy is already waiting for review.", 409)
        # Fetch counters (and faction, if needed) before the write transaction so a slow Torn
        # call doesn't hold the DB lock.
        stats, fetch_error = read_fresh_stats(player_id, now)
        prefetch_player_faction(player_id, now)
        with conn:
            conn.execute("BEGIN IMMEDIATE")   # t327u: check and file under the write lock (no duplicate claims from races)
            if keyless and conn.execute("SELECT 1 FROM claims WHERE policy_id = ? AND status = 'needs_review' LIMIT 1",
                                        (policy_id,)).fetchone():
                kind, a, b = "error", "A claim on this policy is already waiting for review.", 409
            else:
                kind, a, b = file_manual_claim(conn, row, event_text, now, stats=stats, fetch_error=fetch_error)
            if kind == "ok" and others:   # t287u: several policies matched, so the owner picks the right one
                ids = ", ".join(f"#{i}" for i in others)
                conn.execute("UPDATE claims SET status = 'needs_review', note = COALESCE(note, '') || ? WHERE id = ?",
                             (f" Keyless Claim Bot without a policy ID: more than one of this player's policies covered this "
                              f"overdose. Filed on policy #{row['id']}; other candidates: {ids}. Check which policy should pay it.",
                              a))
                b = f"Claim #{a} submitted and is waiting for review."
    finally:
        conn.close()
    if kind == "error":
        return err(a, b)
    if kind == "already":
        return jsonify({"success": True, "claim_id": a, "already_filed": True, "message": b})
    return jsonify({"success": True, "claim_id": a, "message": b})


def _player_claim_same_overdose(conn, player_id, parsed):
    """t287u: a live claim by this player for the same overdose (by time), on any of their policies, if any."""
    t = parsed.get("od_time") if parsed else None
    if not t:
        return None
    rows = conn.execute("""SELECT * FROM claims WHERE player_id = ? AND status != 'rejected'
                           AND (od_time IS NOT NULL OR window_start IS NOT NULL) ORDER BY id""", (player_id,)).fetchall()
    for r in rows:
        lo, hi = r["window_start"], r["od_time"]
        if hi and abs(hi - t) <= CLAIM_CLOCK_SLACK:
            return r
        if lo is not None and hi is not None and lo - CLAIM_CLOCK_SLACK <= t <= hi + CLAIM_CLOCK_SLACK:
            return r
    return None


def match_keyless_policy(conn, player_id, event_text, now):
    """t287u: keyless Claim Bot claim without a policy ID. Picks the player's policy the way forwards do.
    Returns ("pick", policy_row, other_candidate_ids) | ("already", claim_id, message) | ("error", message, status)."""
    fmt_problem = check_events_format(event_text)
    if fmt_problem:
        return "error", fmt_problem, 400
    events = parse_overdose_events(event_text)
    if not events:
        return "error", NOT_AN_OD_EVENT, 400
    od = choose_overdose_event(events, None, now)
    t = od.get("od_time")
    if t is None:
        return "error", ("No time was found in your pasted event, so your policy could not be matched. "
                         "Paste the time-stamped overdose event from your Events page."), 400
    prior = _player_claim_same_overdose(conn, player_id, od)
    if prior:
        return "already", prior["id"], f"Claim #{prior['id']} for this overdose was already filed."
    rows, cov, cov_drug = _forward_policies(conn, player_id, od.get("drug"), t)
    if not rows:
        return "error", "No paid policy found for this player ID.", 404
    if not cov:
        return "error", f"No paid policy of yours covered that overdose at {format_tct(t)} TCT.", 409
    if not cov_drug:
        name = DRUG_DISPLAY.get(od.get("drug"), od.get("item") or od.get("drug"))
        return "error", f"That overdose was on {name}, which your policy covering {format_tct(t)} TCT does not cover.", 409
    usable = [p for p in cov_drug if claimable(p, now)] or cov_drug
    if len(usable) == 1:
        return "pick", usable[0], []
    return "pick", usable[0], [p["id"] for p in usable[1:]]


# ----------------------------------------------------------------------------- forwarded events (t276u)
# A customer can forward their overdose event to OompaX from the Torn Events page. It arrives in OompaX's events as:
#   "22:10:19 - 14/12/26 <a ...XID=..>MrThikkums</a> sent you an event: 18:46:30 - 20/10/26 You popped the ecstasy pill ..."
# (owner's plain-text copy: "22:10:19 - 14/12/26 MrThikkums sent you an event: 18:46:30 - 20/10/26 You popped the ecstasy pill
#  into your mouth and downed a glass of water. You felt no pleasure, but instead a huge headache, followed by nausea and
#  vomiting. You overdosed.")
_RX_FORWARD = re.compile(r"^(?P<sender>.+?)\s+sent you an event:\s*(?P<inner>.*)$", re.I | re.S)


def parse_forwarded_event(raw):
    """Parse "<name> sent you an event: <inner timestamp> <inner text>". Returns
    dict(sender_id, sender_name, inner, od_time, overdose, drug) or None if it is not a forwarded event.
    sender_id comes from the sender's profile link (XID=...), as for payment events; None if there is no link.
    overdose: dict from parse_overdose_events for the inner text (wording (a) or (b)), or None."""
    if not raw or "sent you an event" not in str(raw).lower():
        return None
    raw = str(raw)
    if "&lt;" in raw.lower():
        raw = html.unescape(raw)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw))).strip()
    lead = _RX_TCT.match(text)
    if lead:
        text = text[lead.end():].strip()
    m = _RX_FORWARD.match(text)
    if not m:
        return None
    sender_html = raw[:max(0, raw.lower().find("sent you an event"))]
    xid = re.search(r"XID=(\d+)", sender_html, re.I)
    inner = m.group("inner").strip()
    tm = _RX_TCT.match(inner)
    od_time = parse_tct_timestamp(inner[:tm.end()]) if tm else None
    evs = parse_overdose_events(inner)
    od = None
    if evs and check_events_format(inner) is None:
        od = dict(evs[0])
        if od.get("od_time") is None:
            od["od_time"] = od_time
    return {"sender_id": int(xid.group(1)) if xid else None, "sender_name": m.group("sender").strip(),
            "inner": inner, "od_time": od_time, "overdose": od, "drug": od.get("drug") if od else None}


def find_filed_same_overdose(conn, policy, parsed):
    """A hand-filed claim (manual paste or earlier forward) on this policy for the same overdose time, if any."""
    t = parsed.get("od_time") if parsed else None
    if not t:
        return None
    return conn.execute("""SELECT * FROM claims WHERE policy_id = ? AND source IN ('manual', 'forward', 'manual+auto', 'forward+auto')
                           AND status != 'rejected' AND od_time IS NOT NULL AND ABS(od_time - ?) <= ?
                           ORDER BY id DESC LIMIT 1""", (policy["id"], t, CLAIM_CLOCK_SLACK)).fetchone()


def _record_forward(conn, eid, f, ts, raw, outcome, reason, now, claim_id=None, policy_id=None):
    od = (f or {}).get("overdose") or {}
    conn.execute("""INSERT OR IGNORE INTO forwarded_events (event_id, sender_id, sender_name, event_time, od_time, drug,
                            raw_text, outcome, reason, claim_id, policy_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (eid, (f or {}).get("sender_id"), (f or {}).get("sender_name"), ts,
                  od.get("od_time") or (f or {}).get("od_time"), od.get("drug"), raw[:2000], outcome, reason,
                  claim_id, policy_id, now))
    if conn.execute("SELECT changes()").fetchone()[0]:
        notify_forward(conn, eid, outcome, claim_id)   # t293u: every new forward; sent after commit


def _forward_policies(conn, player_id, drug, od_time):
    """The sender's paid policies that covered od_time (and the drug, if known), best first."""
    rows = conn.execute("""SELECT * FROM policies WHERE player_id = ? AND paid_at IS NOT NULL
                           AND status IN ('active', 'expired', 'claimed') ORDER BY end_time, id""", (player_id,)).fetchall()
    cov = [r for r in rows if in_coverage(r, od_time)]
    if drug:
        cov_drug = [r for r in cov if drug in POLICY_DRUGS.get(r["policy_type"], set())]
    else:
        cov_drug = cov
    return rows, cov, cov_drug


def process_forwarded_events(conn, events, now):
    """t276u: file claims for overdose events forwarded to OompaX. Each forwarded event id is handled once.
    Returns list of filed claim ids."""
    filed = []
    since = int(get_setting(conn, "forwards_since", "0") or 0)
    done = {r[0] for r in conn.execute("SELECT event_id FROM forwarded_events")}
    for eid, ev in sorted(events.items(), key=lambda kv: int((kv[1] or {}).get("timestamp") or 0)):
        eid = str(eid)
        if eid in done or not isinstance(ev, dict):
            continue
        raw = str(ev.get("event", ""))
        f = parse_forwarded_event(raw)
        if not f:
            continue
        ts = int(ev.get("timestamp") or 0)
        if ts < since:
            continue   # forwards from before this feature was installed are not filed late
        done.add(eid)
        try:
            _handle_forward(conn, eid, f, ts, raw, now, filed)
        except Exception as e:   # never break the payment poll
            log.exception("Forwarded event %s failed", eid)
            _record_forward(conn, eid, f, ts, raw, "error", f"Could not process this forward: {type(e).__name__}", now)
    return filed


def _handle_forward(conn, eid, f, ts, raw, now, filed):
    who = f"{f['sender_name']}" + (f" [{f['sender_id']}]" if f["sender_id"] else "")
    od = f["overdose"]
    if not od:
        _record_forward(conn, eid, f, ts, raw, "not_overdose", "Forwarded event is not an overdose event; no claim.", now)
        return
    if not f["sender_id"]:
        _record_forward(conn, eid, f, ts, raw, "needs_review",
                        f"No profile link (XID) for the sender {who} in the event, so the sender could not be identified. "
                        "Check who sent it and file the claim by hand if it is covered.", now)
        return
    pid = f["sender_id"]
    t = od.get("od_time")
    if t is None:
        _record_forward(conn, eid, f, ts, raw, "needs_review", "No timestamp on the forwarded overdose event.", now)
        return
    rows, cov, cov_drug = _forward_policies(conn, pid, od.get("drug"), t)
    if not rows:
        _record_forward(conn, eid, f, ts, raw, "unmatched", f"No paid policy for {who}.", now)
        return
    if not cov:
        _record_forward(conn, eid, f, ts, raw, "rejected",
                        f"No policy of {who} covered the overdose at {format_tct(t)} TCT.", now)
        return
    if not cov_drug:
        name = DRUG_DISPLAY.get(od.get("drug"), od.get("item") or od.get("drug"))
        _record_forward(conn, eid, f, ts, raw, "rejected",
                        f"Overdose on {name}, which {who}'s policy covering {format_tct(t)} TCT does not cover.", now,
                        policy_id=cov[0]["id"])
        return
    if ts - t > CLAIM_GRACE + CLAIM_CLOCK_SLACK:
        _record_forward(conn, eid, f, ts, raw, "rejected",
                        f"Forwarded at {format_tct(ts)} TCT, more than 24 hours after the overdose at {format_tct(t)} TCT.",
                        now, policy_id=cov_drug[0]["id"])
        return
    # prefer a policy that still has claims left and is within the filing window
    usable = [p for p in cov_drug if claimable(p, ts)] or cov_drug
    last = None
    for policy in usable:
        if conn.execute("SELECT 1 FROM claims WHERE policy_id = ? AND status = 'needs_review' LIMIT 1",
                        (policy["id"],)).fetchone() and not find_filed_same_overdose(conn, policy, od) \
                and not find_matching_auto_claim(conn, policy["id"], od, now):
            last = ("needs_review", f"Policy #{policy['id']} already has a claim waiting for review.", policy["id"])
            continue
        stats, fetch_error = read_fresh_stats(pid, now)
        prefetch_player_faction(pid, now)
        kind, a, b = file_manual_claim(conn, policy, f["inner"], now, stats=stats, fetch_error=fetch_error,
                                       source="forward", assess_at=ts)
        if kind == "ok":
            _record_forward(conn, eid, f, ts, raw, "filed", f"Claim #{a} filed on policy #{policy['id']}.", now, a, policy["id"])
            filed.append(a)
            log.info("Forwarded event %s: claim %s filed on policy %s", eid, a, policy["id"])
            return
        if kind == "already":
            _record_forward(conn, eid, f, ts, raw, "merged", b, now, a, policy["id"])
            return
        last = ("rejected", b, policy["id"])
    outcome, reason, pol = last
    _record_forward(conn, eid, f, ts, raw, outcome, reason, now, policy_id=pol)


def list_forwarded(conn, which="open", limit=200):
    where = "1=1" if which == "all" else FORWARD_OPEN_WHERE
    rows = conn.execute(f"SELECT * FROM forwarded_events WHERE {where} ORDER BY event_time DESC, id DESC LIMIT ?",
                        (limit,)).fetchall()
    return mark_monitored(conn, [{**dict(r), "profile_url": _profile(r["sender_id"]) if r["sender_id"] else None,
             "open": forward_is_open(r)} for r in rows], "sender_id")   # OIB-140


# OIB-138: owner review of forwarded events needing attention (duplicate / dismissed / filed by hand / merged).
# The original outcome and reason are kept; the owner's decision goes in resolution / resolved_at / resolved_note.
FORWARD_OPEN_WHERE = "outcome NOT IN ('filed', 'merged', 'not_overdose') AND resolved_at IS NULL"


def forward_is_open(r):
    return r["outcome"] not in ("filed", "merged", "not_overdose") and ("resolved_at" not in r.keys() or r["resolved_at"] is None)


def _forward_row(conn, fwd_id):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    r = conn.execute("SELECT * FROM forwarded_events WHERE id = ?", (fwd_id,)).fetchone()
    if r is None:
        return None, "Forwarded event not found.", 404
    if not forward_is_open(r):
        what = (r["resolution"] if "resolution" in r.keys() else None) or r["outcome"]
        return None, f"Forwarded event #{r['id']} is already closed ({what}).", 409
    return r, None, 200


def _forward_close(conn, fwd_id, resolution, note, now, via, **cols):
    sets = {"resolution": resolution, "resolved_at": now, "resolved_note": str(note or "").strip()[:300] or None,
            "resolved_via": via, **cols}
    conn.execute(f"UPDATE forwarded_events SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", (*sets.values(), fwd_id))
    log.info("Forwarded event %s marked %s by owner (%s)", fwd_id, resolution, via)


def resolve_forward(conn, fwd_id, action, note, now, via="dashboard"):
    """Mark an open forwarded event as 'duplicate' or 'dismissed'. Returns (ok, message, http_status)."""
    r, msg, code = _forward_row(conn, fwd_id)
    if r is None:
        return False, msg, code
    _forward_close(conn, fwd_id, action, note, now, via)
    return True, f"Forwarded event #{fwd_id} marked as {'a duplicate' if action == 'duplicate' else 'dismissed'}.", 200


def file_forward_claim(conn, fwd_id, policy_id, note, now, via="dashboard"):
    """File the claim for an open forwarded event by hand on policy policy_id (default: the row's policy).
    Returns (ok, message, http_status, claim_id, outcome)."""
    def bad(msg, code):
        return False, msg, code, None, None
    r, msg, code = _forward_row(conn, fwd_id)
    if r is None:
        return bad(msg, code)
    raw_pid = policy_id if policy_id not in (None, "") else r["policy_id"]
    if raw_pid in (None, ""):
        return bad("Enter the policy number to file this claim on.", 400)
    try:
        pid = int(str(raw_pid).strip().lstrip("#")) if not isinstance(raw_pid, bool) else None
        if pid is None:
            raise ValueError
    except (TypeError, ValueError):
        return bad("Policy number must be a whole number.", 400)
    policy = conn.execute("SELECT * FROM policies WHERE id = ?", (pid,)).fetchone()
    if policy is None:
        return bad(f"Policy #{pid} not found.", 404)
    if policy["paid_at"] is None:
        return bad(f"Policy #{pid} was never paid, so no claim can be filed on it.", 409)
    if r["sender_id"] and policy["player_id"] != r["sender_id"]:
        return bad(f"Policy #{pid} belongs to another player, not {r['sender_name'] or 'the sender'} [{r['sender_id']}].", 409)
    f = parse_forwarded_event(r["raw_text"] or "")
    if not f or not f.get("overdose"):
        return bad("The forwarded event text is not a readable overdose event, so no claim can be filed from it.", 409)
    try:
        stats, fetch_error = read_fresh_stats(policy["player_id"], now)
        prefetch_player_faction(policy["player_id"], now)
    except Exception:   # Torn unavailable: file for review, never crash
        stats, fetch_error = None, "could not verify"
    kind, a, b = file_manual_claim(conn, policy, f["inner"], now, stats=stats, fetch_error=fetch_error,
                                   source="forward", assess_at=r["event_time"] or now)
    if kind == "error":
        return bad(f"Could not file the claim on policy #{pid}: {a}", b if isinstance(b, int) and b >= 400 else 409)
    outcome = "filed" if kind == "ok" else "merged"
    reason = (f"Claim #{a} filed by hand on policy #{pid} from the Owner Dashboard." if outcome == "filed"
              else f"{b} Linked by hand from the Owner Dashboard.")
    _forward_close(conn, fwd_id, outcome, note, now, via, outcome=outcome, reason=reason, claim_id=a, policy_id=pid)
    try:
        notify_forward(conn, r["event_id"], outcome, a)   # sends the deferred new-claim alert for a new claim
    except Exception as ex:
        log.warning("Forwarded event %s notification skipped: %s", fwd_id, type(ex).__name__)
    msg = (f"Claim #{a} filed on policy #{pid}. Forwarded event #{fwd_id} closed." if outcome == "filed"
           else f"{b} Forwarded event #{fwd_id} linked to claim #{a} and closed.")
    return True, msg, 200, a, outcome



# ----------------------------------------------------------------------------- Discord owner notifications (t290u)
# Optional. The webhook URL comes from DISCORD_WEBHOOK_URL or discord_webhook.txt (BASE_DIR, then DATA_DIR).
# It is never logged and never sent to the browser. Notifications are queued on the DB connection and sent only
# after the transaction commits, in a background daemon thread, so they never affect a request, the poller or the DB.
DISCORD_WEBHOOK_PREFIXES = ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")
DISCORD_MAX_CONTENT = 1900
DISCORD_TIMEOUT = 5
_notify_sent = set()            # (kind, id) already queued in this process
_notify_lock = threading.Lock()
_notify_threads = []


DISCORD_WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d{1,2}/)?webhooks/[^/\s]+(?:/[^/\s]+)*$")


def _clean_webhook(value):
    """t306u: trim whitespace, a UTF-8 BOM, surrounding quotes and a pasted 'DISCORD_WEBHOOK_URL=' prefix."""
    v = str(value or "").replace("\ufeff", "").strip()
    if v.upper().startswith("DISCORD_WEBHOOK_URL="):
        v = v.split("=", 1)[1].strip()
    for _ in range(2):
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1].strip()
    v = re.split(r"[?#]", v, maxsplit=1)[0].strip()   # drop ?wait=true or #fragments copied from docs
    v = v.rstrip("/")                                   # t317u: a trailing slash was accepted before 539f0b4
    m = re.match(r"^(https://)([^/]+)(/.*)?$", v, re.I)
    if m:                                               # t317u: scheme and host are case-insensitive
        v = "https://" + m.group(2).lower() + (m.group(3) or "")
    return v


def _valid_webhook(url):
    return bool(DISCORD_WEBHOOK_RE.match(_clean_webhook(url)))


def discord_webhook():
    """(url, source) where source is 'env' or 'file'; (None, None) if not configured; (None, 'invalid') if set but not a
    Discord webhook URL. t306u: the returned URL is cleaned (whitespace, quotes, BOM, variable-name prefix removed)."""
    env = _clean_webhook(os.environ.get("DISCORD_WEBHOOK_URL", ""))
    if env:
        return (env, "env") if _valid_webhook(env) else (None, "invalid")
    for folder in dict.fromkeys([BASE_DIR, DATA_DIR]):
        path = os.path.join(folder, "discord_webhook.txt")
        try:
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as f:
                    val = _clean_webhook(f.read())
                if val:
                    return (val, "file") if _valid_webhook(val) else (None, "invalid")
        except OSError:
            return None, "invalid"
    return None, None


def _webhook_raw_source():
    """t317u: (raw value, where) for the configured webhook, env first then discord_webhook.txt. Never logged."""
    env = os.environ.get("DISCORD_WEBHOOK_URL", "")
    if _clean_webhook(env):
        return env, "DISCORD_WEBHOOK_URL"
    for folder in dict.fromkeys([BASE_DIR, DATA_DIR]):
        path = os.path.join(folder, "discord_webhook.txt")
        try:
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as f:
                    val = f.read()
                if _clean_webhook(val):
                    return val, "discord_webhook.txt"
        except OSError:
            return "", "discord_webhook.txt"
    return "", None


def webhook_problem():
    """t317u: safe description of why a set value is not accepted (never the value itself)."""
    raw, where = _webhook_raw_source()
    v = _clean_webhook(raw)
    if not v:
        return None
    low = v.lower()
    if low.startswith("http://"):
        why = "it starts with http:// instead of https://"
    elif not low.startswith("https://"):
        why = "it does not start with https://"
    else:
        host = low[8:].split("/", 1)[0]
        if not re.match(r"^(?:(?:ptb|canary)\.)?discord(?:app)?\.com$", host):
            why = "the host is not discord.com or discordapp.com"
        elif "/webhooks/" not in low:
            why = "the path does not contain /api/webhooks/ (a channel link is not a webhook URL)"
        elif any(ch.isspace() for ch in v):
            why = "it contains a space or line break in the middle"
        else:
            why = "it is not shaped like https://discord.com/api/webhooks/<id>/<token>"
    return f"{where or 'the configured value'}: {why}"


_webhook_last_logged = {"st": None}


def _log_webhook_check(st):
    """t317u: safe log line when the dashboard checks the webhook state and the case changed (never the value)."""
    if _webhook_last_logged["st"] == st:
        return
    _webhook_last_logged["st"] = st
    if st == "configured":
        log.info("Discord webhook check: configured")
    elif st == "invalid":
        log.warning("Discord webhook check: set but not a Discord webhook URL (%s)", webhook_problem())
    else:
        log.info("Discord webhook check: not set (DISCORD_WEBHOOK_URL missing or empty on this server, no discord_webhook.txt)")


def webhook_status():
    """t317u: 'configured', 'not_set' or 'invalid'."""
    url, source = discord_webhook()
    return "configured" if url else ("invalid" if source == "invalid" else "not_set")


def log_discord_status():
    st = webhook_status()
    if st == "configured":
        log.info("Discord notifications: on (%s)", discord_webhook()[1])
    elif st == "invalid":
        log.warning("Discord notifications: off - webhook set but not a Discord webhook URL (%s)", webhook_problem())
    else:
        log.info("Discord notifications: off - webhook not set (DISCORD_WEBHOOK_URL missing or empty, no discord_webhook.txt)")


def _discord_reason(code):
    """t306u: plain-language reason for a Discord HTTP status (never includes the URL)."""
    return {400: "Discord rejected the message", 401: "invalid webhook", 403: "webhook not allowed or blocked",
            404: "webhook not found (deleted or wrong URL)", 429: "rate limited by Discord, try again shortly"}.get(
        code, "Discord server error, try again later" if code >= 500 else "unexpected response")


def _discord_post(url, content):
    """POST {"content": ...} to the webhook. Returns (ok, detail). Never raises; never includes the URL in detail."""
    body = json.dumps({"content": content[:DISCORD_MAX_CONTENT], "allowed_mentions": {"parse": []}}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "od-insurance-notify (https://www.tornodinsurance.com)"})
    try:
        with urllib.request.urlopen(req, timeout=DISCORD_TIMEOUT) as resp:
            code = resp.getcode()
        return 200 <= code < 300, f"HTTP {code}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {_discord_reason(e.code)}"
    except Exception as e:
        reason = getattr(e, "reason", e)
        if isinstance(e, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            return False, "network timeout: Discord did not answer in time"
        if isinstance(e, ValueError) and not isinstance(reason, OSError):
            return False, "invalid URL format"
        return False, f"network error ({type(reason).__name__ if reason is not e else type(e).__name__}): could not reach Discord"


def _notify_clean(text, limit=120):
    text = re.sub(r"\s+", " ", str(text if text is not None else "")).strip()
    text = text.replace("@", "@\u200b")   # no @everyone / @here / role pings even if mentions were allowed
    return text if len(text) <= limit else text[:limit - 1] + "…"


NOTIFY_KINDS = ("policy", "claim", "forward", "unmatched", "refund", "poller", "sales", "referral",   # t293u, t303u
                "backup", "reserve", "summary")   # t337u: daily backup failures, reserve threshold, daily summary


def notify_disabled_kinds():
    """t293u: kinds switched off with NOTIFY_DISABLE (comma list). Unknown names are ignored."""
    raw = os.environ.get("NOTIFY_DISABLE", "")
    return {k.strip().lower() for k in raw.split(",") if k.strip().lower() in NOTIFY_KINDS}


def notify_kind_enabled(kind):
    return kind not in notify_disabled_kinds()


NOTIFY_SWITCH_KEY = "notify_enabled"   # t295u: master switch in the settings table; missing = ON


def notify_switch_on(conn=None):
    """t295u: the dashboard/CLI master switch for Discord alerts. Default ON. Never raises."""
    own = conn is None
    try:
        if own:
            conn = db()
        return str(get_setting(conn, NOTIFY_SWITCH_KEY, "1")).strip() != "0"
    except Exception:
        return True
    finally:
        if own and conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def set_notify_switch(conn, on):
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (NOTIFY_SWITCH_KEY, "1" if on else "0"))


def notify_state():
    """t295u: state for the owner dashboard (never the URL)."""
    configured = bool(discord_webhook()[0])
    switch = notify_switch_on()
    st = webhook_status()
    _log_webhook_check(st)
    return {"webhook_configured": configured, "alerts_enabled": switch, "alerts_active": configured and switch,
            "webhook_status": st, "webhook_problem": webhook_problem() if st == "invalid" else None}


def notify_high_claim_xanax():
    """t293u: payout (Xanax) at or above which a new-claim alert is marked HIGH VALUE (env NOTIFY_HIGH_CLAIM_XANAX)."""
    try:
        v = int(str(os.environ.get("NOTIFY_HIGH_CLAIM_XANAX", "50")).strip())
        return v if v > 0 else 50
    except ValueError:
        return 50


def _notify_queue(conn, kind, ident, content):
    try:
        if not discord_webhook()[0]:
            return
        if not notify_kind_enabled(kind):   # t293u: per-type opt-out
            return
        if not notify_switch_on(conn):      # t295u: master switch off
            return
        key = (kind, ident)
        with _notify_lock:
            if key in _notify_sent:
                return
            _notify_sent.add(key)
        if conn.in_transaction or getattr(conn, "_notify_depth", 0) > 0:
            conn.__dict__.setdefault("_notify_pending", []).append((kind, content))
        else:
            _notify_dispatch([(kind, content)])
    except Exception as e:
        log.warning("Discord notification not queued: %s", type(e).__name__)


def _notify_flush(conn):
    pending = conn.__dict__.pop("_notify_pending", None)
    if pending:
        _notify_dispatch(pending)


def _notify_drop(conn):
    conn.__dict__.pop("_notify_pending", None)


def _notify_dispatch(contents):
    url = discord_webhook()[0]
    if not url:
        return
    def run():
        for kind, content in contents:
            if not notify_kind_enabled(kind):
                continue
            if not notify_switch_on():      # t295u: master switch may have been turned off meanwhile
                continue
            try:
                ok, detail = _discord_post(url, content)
                if not ok:
                    log.warning("Discord notification failed (%s): %s", kind, detail)
            except Exception as e:
                log.warning("Discord notification failed: %s", type(e).__name__)
    t = threading.Thread(target=run, name="discord-notify", daemon=True)
    with _notify_lock:
        _notify_threads[:] = [x for x in _notify_threads if x.is_alive()]
        _notify_threads.append(t)
    t.start()


def notify_wait(timeout=10):
    """Wait for queued notification threads (tests and CLI)."""
    end = time.time() + timeout
    for t in list(_notify_threads):
        t.join(max(0.0, end - time.time()))


_NOTIFY_SOURCE = {"auto": "automatic check", "manual": "Claim Bot (manual)", "forward": "forwarded event",
                  "manual+auto": "Claim Bot + automatic check", "forward+auto": "forwarded event + automatic check"}


def _claim_alert_text(conn, claim_id, forward=None):
    """(text, claim row) for a new-claim alert, or (None, None). forward: forwarded_events row when the claim came from one."""
    c = conn.execute("""SELECT c.id, c.policy_id, c.player_id, c.status, c.source, c.drug, c.payout, c.payout_json, p.player_name
                        FROM claims c LEFT JOIN policies p ON p.id = c.policy_id WHERE c.id = ?""", (claim_id,)).fetchone()
    if c is None:
        return None, None
    who = f"{_notify_clean(c['player_name'] or '?', 60)} [{c['player_id']}]"
    status = {"pending": "pending (to pay)", "needs_review": "needs_review"}.get(c["status"], c["status"])
    payout = "?" if c["payout"] is None else f"{c['payout']} Xanax"
    flags = []
    try:
        if c["payout"] is not None and int(c["payout"]) >= notify_high_claim_xanax():
            flags.append(f"HIGH VALUE (payout >= {notify_high_claim_xanax()} Xanax)")
    except (TypeError, ValueError):
        pass
    try:
        chk = (json.loads(c["payout_json"] or "{}") or {}).get("odx_check") or {}
        if c["status"] == "needs_review" and chk.get("odx_check") not in (None, "not_applicable", "same_faction"):
            flags.append("OVERDOSE X REVIEW")
    except (ValueError, TypeError, AttributeError):
        pass
    prefix = ("[" + "] [".join(flags) + "] ") if flags else ""
    src = _NOTIFY_SOURCE.get(c["source"], c["source"] or "?")
    if forward is not None:
        src = f"forwarded event #{forward['id']} ({_notify_clean(forward['event_id'], 40)})"
    content = (f"{prefix}New claim #{c['id']}: {who}, policy #{c['policy_id']}, drug {c['drug'] or '?'}, status {status}, "
               f"payout {payout}, source {src}.\n"
               "Review: venv/bin/python app.py claims")
    return content, c


def notify_claim(conn, claim_id):
    try:
        content, c = _claim_alert_text(conn, claim_id)
        if c is None:
            return
        _notify_queue(conn, "claim", c["id"], content)
    except Exception as e:
        log.warning("Discord claim notification skipped: %s", type(e).__name__)


def notify_forward(conn, eid, outcome, claim_id=None):
    """t293u: every newly recorded forward. When the forward filed a NEW claim, one combined message is sent instead of
    two: the new-claim alert (kind 'claim') naming the forward; if claim alerts are switched off, the forward alert
    (kind 'forward') names the claim."""
    try:
        deferred = conn.__dict__.get("_notify_defer_claims") or set()
        new_claim = outcome == "filed" and claim_id is not None and claim_id in deferred
        if new_claim:
            deferred.discard(claim_id)
        r = conn.execute("SELECT * FROM forwarded_events WHERE event_id = ?", (str(eid),)).fetchone()
        if r is None:
            return
        if new_claim and notify_kind_enabled("claim"):
            content, c = _claim_alert_text(conn, claim_id, forward=r)
            if c is not None:
                _notify_queue(conn, "claim", c["id"], content)
                return
        who = f"{_notify_clean(r['sender_name'] or '?', 60)}" + (f" [{r['sender_id']}]" if r["sender_id"] else "")
        content = (f"Forwarded event #{r['id']} ({_notify_clean(r['event_id'], 40)}) from {who}: {outcome}. "
                   f"Reason: {_notify_clean(r['reason'] or '-', 400)}\n"
                   "Review: venv/bin/python app.py forwards")
        _notify_queue(conn, "forward", r["id"], content)
    except Exception as e:
        log.warning("Discord forward notification skipped: %s", type(e).__name__)


def notify_unmatched(conn, event_id):
    try:
        u = conn.execute("SELECT * FROM unmatched_payments WHERE event_id = ?", (str(event_id),)).fetchone()
        if u is None or u["status"] != "open":
            return
        who = f"{_notify_clean(u['sender_name'] or '?', 60)}" + (f" [{u['sender_id']}]" if u["sender_id"] else "")
        amount = f"{u['qty']}x {u['item'] or '?'}" if u["qty"] else f"? {u['item'] or ''}".strip()
        content = (f"New unmatched payment #{u['id']}: {amount} from {who}, message \"{_notify_clean(u['message'] or '(none)', 120)}\". "
                   f"Reason: {_notify_clean(u['reason'] or '-', 300)}\n"
                   "Review: venv/bin/python app.py unmatched")
        _notify_queue(conn, "unmatched", u["id"], content)
    except Exception as e:
        log.warning("Discord unmatched notification skipped: %s", type(e).__name__)


def _policy_alert_who(p):
    return f"{_notify_clean(p['player_name'] or '?', 60)} [{p['player_id']}]"


def notify_policy_paid(conn, policy_id):
    """t293u: a policy became paid (payment matched, credited from unmatched, confirmed by the owner, test mode)."""
    try:
        p = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
        if p is None:
            return
        ref = conn.execute("SELECT code FROM referrals WHERE referred_id = ?", (p["player_id"],)).fetchone()
        window = (f"{format_tct(p['paid_at'])} to {format_tct(p['end_time'])} TCT" if p["paid_at"] and p["end_time"] else "?")
        content = (f"New policy purchased: policy #{p['id']}, {_policy_alert_who(p)}, "
                   f"{_notify_clean(policy_display_name(p['policy_type']), 80)}, premium {p['premium']} Xanax, "
                   f"coverage {window}" + (f", referral code {_notify_clean(ref['code'], 20)}" if ref and ref["code"] else "")
                   + ".\nReview: venv/bin/python app.py summary")
        _notify_queue(conn, "policy", p["id"], content)
    except Exception as e:
        log.warning("Discord policy notification skipped: %s", type(e).__name__)


def notify_refund_owed(conn, policy_id):
    """t293u: a paid policy was rejected by the rules, so a refund is owed."""
    try:
        p = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
        if p is None or p["status"] != "rejected":
            return
        content = (f"Refund owed: policy #{p['id']}, {_policy_alert_who(p)}, "
                   f"{_notify_clean(policy_display_name(p['policy_type']), 80)}, paid {p['premium']} Xanax, was rejected. "
                   f"Reason: {_notify_clean(p['note'] or '-', 300)}\n"
                   "Review: venv/bin/python app.py refunds")
        _notify_queue(conn, "refund", p["id"], content)
    except Exception as e:
        log.warning("Discord refund notification skipped: %s", type(e).__name__)


def notify_sales(conn, sales_open, via):
    """t293u: sales paused/resumed from the dashboard or the CLI."""
    try:
        state = "RESUMED (sales ON)" if sales_open else "PAUSED (sales OFF)"
        _notify_queue(conn, "sales", f"{int(time.time() * 1000)}-{via}",
                      f"Sales {state}, changed from the {via}.\nCheck: venv/bin/python app.py sales status")
    except Exception as e:
        log.warning("Discord sales notification skipped: %s", type(e).__name__)


# t293u: poller / owner key health. In-process state: at most one alert per hour per error type, one "recovered" after.
POLL_ERROR_REPEATS = 3            # Torn/network errors must repeat this many polls in a row before alerting
POLL_ALERT_INTERVAL = 3600
_poll_health = {"problem": None, "torn_failures": 0, "alerted": set(), "last_alert": {}}
_POLL_PROBLEM_TEXT = {
    "owner_key_missing": "owner key missing",
    "owner_key_invalid": "owner key invalid",
    "owner_key_access": "owner key access too low",
    "torn_error": "Torn API errors",
}


def _poll_error_type(e):
    msg = str(e).lower()
    if "incorrect key" in msg or "invalid key" in msg or "key is invalid" in msg:
        return "owner_key_invalid"
    if "access level" in msg or "not high enough" in msg:
        return "owner_key_access"
    return "torn_error"


def _notify_now(kind, content):
    """Send outside any request transaction (health alerts); never raises."""
    try:
        if discord_webhook()[0] and notify_kind_enabled(kind) and notify_switch_on():
            _notify_dispatch([(kind, content)])
    except Exception as e:
        log.warning("Discord notification not sent: %s", type(e).__name__)


def notify_poller(conn, problem, detail=None):
    """t293u: problem is an error type, or None when the payment poll succeeded. Never includes the key."""
    try:
        now = time.time()
        h = _poll_health
        if problem is None:
            h["torn_failures"] = 0
            if h["alerted"]:
                _notify_now("poller", "Payment/OD poller recovered: Torn payment checks are working again.\n"
                                      "Check: venv/bin/python app.py notify-status")
            h["alerted"].clear()
            h["problem"] = None
            return
        h["problem"] = problem
        if problem == "torn_error":
            h["torn_failures"] += 1
        last = h["last_alert"].get(problem)
        if last is not None and now - last < POLL_ALERT_INTERVAL:
            return
        h["last_alert"][problem] = now
        h["alerted"].add(problem)
        what = _POLL_PROBLEM_TEXT.get(problem, problem)
        extra = f" Last error: {_notify_clean(detail, 200).rstrip('.')}." if detail and problem != "owner_key_missing" else ""
        if problem in ("owner_key_invalid", "owner_key_access", "owner_key_missing"):   # t319u: safe key diagnostic + plain hint
            hint = _poll_health.get("hint")
            extra += (f" {hint}." if hint else "") + f" Check: {owner_key_diagnostic()['text']}."
        rep = " Payments and forwarded events are not being checked until this is fixed." 
        _notify_now("poller", f"Payment/OD poller problem: {what}.{extra}{rep}\n"
                              "Check: venv/bin/python app.py notify-status (owner key: owner_key.txt or TORN_OWNER_KEY)")
    except Exception as e:
        log.warning("Discord poller notification skipped: %s", type(e).__name__)


def referral_link_for(player_id):
    """t303u: the referral link as the site shows it (<site>/?ref=<player id>). Base: env PUBLIC_SITE_URL, else the
    current request's site, else the Railway public domain; otherwise the relative /?ref=<id>."""
    base = os.environ.get("PUBLIC_SITE_URL", "").strip().rstrip("/")
    if not base:
        try:
            if has_request_context():
                base = request.url_root.rstrip("/")
        except Exception:
            base = ""
    if not base and os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip():
        base = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"].strip().strip("/")
    return f"{base}/?ref={int(player_id)}"


def notify_referral_code(conn, player_id, code):
    """t303u: a customer's referral code was created for the first time."""
    try:
        name = conn.execute("SELECT player_name FROM policies WHERE player_id = ? AND player_name IS NOT NULL ORDER BY id DESC LIMIT 1",
                            (player_id,)).fetchone()
        who = f"{_notify_clean(name['player_name'] if name else '?', 60)} [{player_id}]"
        content = (f"New referral link: {who} created code {_notify_clean(code, 20)}\n"
                   f"Link: {referral_link_for(player_id)}\n"
                   "Review: venv/bin/python app.py referral-report")
        _notify_queue(conn, "referral", player_id, content)
    except Exception as e:
        log.warning("Discord referral notification skipped: %s", type(e).__name__)


def cli_notify(cmd):
    url, source = discord_webhook()
    if cmd in ("on", "off"):
        changed, notice = change_notify_switch(cmd == "on", "CLI")
        print(f"Discord alerts switch: {'ON' if cmd == 'on' else 'OFF'}" + ("" if changed else " (already)"))
        if notice is not None:
            print(f"Discord message 'turned {cmd.upper()}' {'sent' if notice[0] else 'failed'}: {notice[1]}")
        elif not url:
            print("Webhook: not configured, so no alerts are sent either way.")
        return 0
    if cmd == "notify-status":
        print("Webhook: " + ("configured" if url else ("not configured (configured value is not a Discord webhook URL)" if source == "invalid" else "not configured")))
        print("Alerts switch: " + ("ON" if notify_switch_on() else "OFF"))
        if url:
            print(f"Discord notifications: on (source: {'DISCORD_WEBHOOK_URL environment variable' if source == 'env' else 'discord_webhook.txt file'})")
        elif source == "invalid":
            print("Discord notifications: off (configured value is not a Discord webhook URL)")
        else:
            print("Discord notifications: off (not configured)")
        off = notify_disabled_kinds()
        print("Alert types enabled: " + (", ".join(k for k in NOTIFY_KINDS if k not in off) or "none"))
        if off:
            print("Alert types disabled (NOTIFY_DISABLE): " + ", ".join(k for k in NOTIFY_KINDS if k in off))
        print(f"High-value claim threshold: {notify_high_claim_xanax()} Xanax (NOTIFY_HIGH_CLAIM_XANAX)")
        print("Owner key: " + owner_key_diagnostic()["text"])   # t319u: never the key
        return 0
    if not url:
        print("Discord notifications: not configured" + (" (configured value is not a Discord webhook URL)" if source == "invalid" else ""))
        return 1
    ok, detail = _discord_post(url, "OD Insurance test notification: Discord alerts are working.\nReview: venv/bin/python app.py claims")
    print(f"Discord test notification {'sent' if ok else 'failed'}: {detail}")
    return 0 if ok else 1


# ----------------------------------------------------------------------------- daily jobs (t337u, batch A)
# Daily automatic backup, reserve threshold warnings and the daily Discord business summary. They run from the
# background poller loop (poller_loop -> daily_tick), so only the one process that holds the poller file lock runs
# them; each daily job also claims its day in the settings table inside BEGIN IMMEDIATE, so even a second process
# could not run the same job twice in one day. Tests and CLI commands never start the loop.
DAILY_SETTINGS = {
    # key: (kind, default, label)
    "reserve_threshold": ("int", "1000", "Reserve warning threshold (Xanax in inventory)"),
    "reserve_alerts_enabled": ("bool", "1", "Discord alert when the reserve falls below the threshold"),
    "reserve_source": ("choice", "auto", "Where the reserve figure comes from: auto, inventory, manual, ledger"),
    "reserve_manual_count": ("count", "", "Xanax count you entered by hand (adjusted by the app's records since)"),
    "backup_auto_enabled": ("bool", "1", "Automatic daily database backup"),
    "backup_time": ("time", "03:30", "Daily backup time (TCT = UTC, HH:MM)"),
    "summary_enabled": ("bool", "1", "Daily Discord business summary"),
    "summary_time": ("time", "00:05", "Daily summary time (TCT = UTC, HH:MM)"),
    # t345u: simple customer page (no key / player ID boxes, no referral UI; pay in game, policy created from the payment).
    # off = the full page as before. Default on; OD_SIMPLE_MODE_DEFAULT=0 changes the default (used by the legacy UI tests).
    "simple_mode": ("bool", "0" if os.environ.get("OD_SIMPLE_MODE_DEFAULT", "1").strip() == "0" else "1",
                    "Simple customer page: pay in game, no key or player ID boxes, no referral UI (off = full page)"),
}
RESERVE_SOURCES = ("auto", "inventory", "manual", "ledger")
RESERVE_INVENTORY_REFRESH = 900       # Torn caches /user/inventory for 15 minutes per category
RESERVE_INVENTORY_MAX_AGE = 2 * 3600  # an inventory reading older than this is not used
RESERVE_REMINDER_EVERY = 86400        # while below the threshold: at most one reminder a day
BACKUP_RETRY_AFTER = 3600             # a failed automatic backup is retried after an hour
_daily_lock = threading.Lock()
_daily_hits = []                      # dashboard "run now" buttons: shared limit
DAILY_NOW_LIMIT = (3, 60)


def _set_setting(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, None if value is None else str(value)))


def daily_setting(conn, key):
    """Typed value of a DAILY_SETTINGS key (default when missing or unreadable)."""
    kind, default, _ = DAILY_SETTINGS[key]
    raw = get_setting(conn, key, default)
    raw = default if raw is None else str(raw).strip()
    if kind == "bool":
        return raw != "0"
    if kind == "int":
        v = to_int(raw)
        return v if v is not None and v >= 0 else int(default)
    if kind == "count":
        v = to_int(raw)
        return v if v is not None and v >= 0 else None
    if kind == "time":
        return raw if _parse_hhmm(raw) is not None else default
    if kind == "choice":
        return raw if raw in RESERVE_SOURCES else default
    return raw


def _parse_hhmm(text):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return h * 60 + mi if 0 <= h <= 23 and 0 <= mi <= 59 else None


def set_daily_setting(conn, key, raw, now=None):
    """Validate and store one daily-jobs setting. Returns (ok, stored value or error message)."""
    if key not in DAILY_SETTINGS:
        return False, "Unknown setting. Settings: " + ", ".join(DAILY_SETTINGS)
    kind = DAILY_SETTINGS[key][0]
    now = int(now or time.time())
    if kind == "bool":
        if isinstance(raw, bool):
            val = "1" if raw else "0"
        elif str(raw).strip().lower() in ("1", "on", "true", "yes"):
            val = "1"
        elif str(raw).strip().lower() in ("0", "off", "false", "no"):
            val = "0"
        else:
            return False, f"{key} must be on or off."
    elif kind == "int":
        v = None if isinstance(raw, bool) else to_int(raw)
        if v is None or v < 0 or v > 10_000_000:
            return False, f"{key} must be a whole number of Xanax (0 or more)."
        val = str(v)
    elif kind == "count":
        if raw is None or str(raw).strip().lower() in ("", "clear", "none", "off"):
            _set_setting(conn, key, "")
            _set_setting(conn, "reserve_manual_at", "")
            _set_setting(conn, "reserve_manual_ledger", "")
            return True, None
        v = None if isinstance(raw, bool) else to_int(raw)
        if v is None or v < 0 or v > 10_000_000:
            return False, f"{key} must be a whole number of Xanax (0 or more), or 'clear'."
        val = str(v)
        _set_setting(conn, "reserve_manual_at", now)
        _set_setting(conn, "reserve_manual_ledger", reserve_ledger(conn)["xanax"])
    elif kind == "time":
        mins = _parse_hhmm(raw)
        if mins is None:
            return False, f"{key} must be a time HH:MM (00:00 to 23:59, TCT/UTC)."
        val = f"{mins // 60:02d}:{mins % 60:02d}"
    else:
        val = str(raw or "").strip().lower()
        if val not in RESERVE_SOURCES:
            return False, f"{key} must be one of: " + ", ".join(RESERVE_SOURCES) + "."
    _set_setting(conn, key, val)
    return True, daily_setting(conn, key)


def _utc_day(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%d")


def _minute_of_day(ts):
    d = datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc)
    return d.hour * 60 + d.minute


def _daily_due(now, hhmm, last_day):
    """True once today's scheduled time (TCT/UTC) has passed and the job has not run today."""
    return last_day != _utc_day(now) and _minute_of_day(now) >= (_parse_hhmm(hhmm) or 0)


def _claim_daily(conn, key, now):
    """Atomically mark job 'key' as done for today. True only for the one caller that claims it."""
    today = _utc_day(now)
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    try:
        if get_setting(conn, key) == today:
            if started:
                conn.execute("ROLLBACK")
            return False
        _set_setting(conn, key, today)
        if started:
            conn.execute("COMMIT")
        return True
    except Exception:
        if started and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


# ---- reserve ------------------------------------------------------------------------------------------------------
def reserve_ledger(conn):
    """The app's own Xanax ledger: received (premiums + uncredited Xanax payments) minus all Xanax payouts paid out
    (claims, Happy Jump refunds, referral rewards) and refunded rejected/unmatched payments. It does not know the owner's
    starting stock or other uses, so it is an estimate, not the inventory."""
    s = summary(conn, int(time.time()))
    try:
        rewards = conn.execute("SELECT COALESCE(SUM(amount_xanax), 0) FROM referral_rewards WHERE status = 'paid'").fetchone()[0]
    except sqlite3.Error:
        rewards = 0
    try:
        hj_paid = conn.execute("""SELECT COALESCE(SUM(r.amount_xanax), 0) FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
                                  WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'""").fetchone()[0]
    except sqlite3.Error:
        hj_paid = 0
    received, paid, refunded = int(s["xanax_received"] or 0), int(s["xanax_paid_out"] or 0), int(s["xanax_refunded"] or 0)
    return {"xanax": received - paid - refunded, "received": received, "paid_out": paid,
            "refunded": refunded, "referral_rewards_paid": int(rewards or 0), "hj_refunds_paid": int(hj_paid or 0)}


def _parse_inventory_xanax(data):
    """Xanax (item 206) the key's owner holds, from a v2 /user/inventory response. Faction-owned (loaned) items are not
    counted. Returns (count, number of items in the page)."""
    inv = data.get("inventory") if isinstance(data, dict) else None
    items = inv.get("items") if isinstance(inv, dict) else inv
    if not isinstance(items, list):
        raise TornError("Unexpected inventory response from the Torn API.")
    total = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        if to_int(it.get("id")) == XANAX_ITEM_ID and not it.get("faction_owned"):
            total += max(0, to_int(it.get("amount")) or 0)
    return total, len(items)


def fetch_owner_xanax_inventory():
    """Read the owner's Xanax count with the owner key: Torn API v2 GET /user/inventory?cat=Drug (documented as
    'Requires minimal access key', cached by Torn for 15 minutes). Raises TornError (never containing the key)."""
    key = load_owner_key()
    if not key:
        raise TornError("No owner key configured (TORN_OWNER_KEY or owner_key.txt).")
    total, offset = 0, 0
    for _ in range(8):
        data = torn_request(f"{TORN_V2}/user/inventory", {"cat": "Drug", "limit": 250, "offset": offset}, key,
                            owner_budget=True, budget_timeout=5)
        n, count = _parse_inventory_xanax(data)
        total += n
        if count < 250:
            break
        offset += 250
    return total


def refresh_reserve_inventory(conn, now=None, force=False):
    """Read the owner's Xanax inventory from Torn at most every 15 minutes (force: now). Stores the result or the safe
    error text in settings. Returns True if a reading was stored."""
    now = int(now or time.time())
    last_try = to_int(get_setting(conn, "reserve_inventory_tried_at", "0")) or 0
    if not force and now - last_try < RESERVE_INVENTORY_REFRESH:
        return False
    with conn:
        _set_setting(conn, "reserve_inventory_tried_at", now)
    try:
        count = fetch_owner_xanax_inventory()
    except Exception as e:   # TornError texts never include the key
        msg = str(e) if isinstance(e, TornError) else f"{type(e).__name__}"
        hint = torn_key_hint(e) if isinstance(e, TornError) else None
        with conn:
            _set_setting(conn, "reserve_inventory_error", (msg + (f" ({hint})" if hint else ""))[:300])
            _set_setting(conn, "reserve_inventory_error_at", now)
        log.info("Reserve: Torn inventory not read: %s", msg)
        return False
    with conn:
        _set_setting(conn, "reserve_inventory", count)
        _set_setting(conn, "reserve_inventory_at", now)
        _set_setting(conn, "reserve_inventory_error", "")
    return True


def reserve_status(conn, now=None):
    """Current reserve vs the threshold, and where the figure comes from.
    auto = Torn inventory (fresh reading) -> manual count adjusted by the ledger since it was entered -> ledger only."""
    now = int(now or time.time())
    thr = daily_setting(conn, "reserve_threshold")
    pref = daily_setting(conn, "reserve_source")
    ledger = reserve_ledger(conn)
    inv = to_int(get_setting(conn, "reserve_inventory", ""))
    inv_at = to_int(get_setting(conn, "reserve_inventory_at", "")) or None
    inv_err = get_setting(conn, "reserve_inventory_error", "") or None
    inv_err_at = to_int(get_setting(conn, "reserve_inventory_error_at", "")) or None
    inv_fresh = inv is not None and inv_at is not None and now - inv_at <= RESERVE_INVENTORY_MAX_AGE
    manual = daily_setting(conn, "reserve_manual_count")
    manual_at = to_int(get_setting(conn, "reserve_manual_at", "")) or None
    manual_ledger = to_int(get_setting(conn, "reserve_manual_ledger", ""))
    manual_est = None
    if manual is not None:
        manual_est = manual + ((ledger["xanax"] - manual_ledger) if manual_ledger is not None else 0)
    source = None
    if pref in ("auto", "inventory") and inv_fresh:
        source = "inventory"
    elif pref == "auto" and manual_est is not None:
        source = "manual"
    elif pref == "manual" and manual_est is not None:
        source = "manual"
    elif pref in ("auto", "ledger"):
        source = "ledger"
    value = {"inventory": inv, "manual": manual_est, "ledger": ledger["xanax"]}.get(source)
    as_of = {"inventory": inv_at, "manual": now, "ledger": now}.get(source)
    labels = {"inventory": "Torn inventory (owner key)", "manual": "your manual count, adjusted by the app's records since",
              "ledger": "estimate from the app's records (received minus paid out)"}
    below = None if value is None else value < thr
    return {"xanax": value, "threshold": thr, "below": below, "gap": None if value is None else value - thr,
            "source": source, "source_label": labels.get(source, "not available"), "as_of": as_of, "preference": pref,
            "alerts_enabled": daily_setting(conn, "reserve_alerts_enabled"),
            "alert_state": get_setting(conn, "reserve_alert_state", "ok") or "ok",
            "inventory": {"xanax": inv, "read_at": inv_at, "fresh": inv_fresh, "error": inv_err, "error_at": inv_err_at},
            "manual": {"count": manual, "entered_at": manual_at, "estimate": manual_est},
            "ledger": ledger}


def _fmt_x(n):
    return f"{int(n):,}" if n is not None else "?"


def reserve_line(st):
    if st["xanax"] is None:
        return f"Reserve: unknown (no reading; threshold {_fmt_x(st['threshold'])} Xanax)"
    verdict = "BELOW threshold by " + _fmt_x(-st["gap"]) if st["below"] else "OK"
    return (f"Reserve: {_fmt_x(st['xanax'])} Xanax ({st['source_label']}) vs threshold {_fmt_x(st['threshold'])}: {verdict}")


def reserve_check_alert(conn, now=None):
    """Alert once when the reserve crosses below the threshold, remind at most once a day while it stays below, and
    re-arm (one 'recovered' line) when it is back at or above the threshold. Returns the alert sent ('below',
    'reminder', 'recovered') or None. The state moves even when Discord is off, so nothing piles up."""
    now = int(now or time.time())
    st = reserve_status(conn, now)
    if st["xanax"] is None:
        return None
    state = st["alert_state"]
    last = to_int(get_setting(conn, "reserve_alert_at", "0")) or 0
    sent = None
    if st["below"]:
        if state != "below":
            sent = "below"
        elif now - last >= RESERVE_REMINDER_EVERY:
            sent = "reminder"
        if sent:
            with conn:
                _set_setting(conn, "reserve_alert_state", "below")
                _set_setting(conn, "reserve_alert_at", now)
            if st["alerts_enabled"]:
                head = "Reserve LOW" if sent == "below" else "Reminder: reserve still LOW"
                tip = (" The Torn inventory could not be read, so this is an estimate: set your real count with"
                       " venv/bin/python app.py setting reserve_manual_count <Xanax>.") if st["source"] == "ledger" else ""
                _notify_now("reserve", f"{head}: {_fmt_x(st['xanax'])} Xanax, below the {_fmt_x(st['threshold'])} Xanax threshold "
                                       f"(source: {st['source_label']}).{tip}\nCheck: venv/bin/python app.py reserve")
    elif state == "below":
        sent = "recovered"
        with conn:
            _set_setting(conn, "reserve_alert_state", "ok")
            _set_setting(conn, "reserve_alert_at", now)
        if st["alerts_enabled"]:
            _notify_now("reserve", f"Reserve recovered: {_fmt_x(st['xanax'])} Xanax, at or above the {_fmt_x(st['threshold'])} "
                                   f"Xanax threshold (source: {st['source_label']}).")
    return sent


# ---- backups ------------------------------------------------------------------------------------------------------
def record_backup_result(conn, now, path=None, error=None, auto=False):
    with conn:
        if error is None:
            _set_setting(conn, "backup_last_ok_at", now)
            _set_setting(conn, "backup_last_ok_day", _utc_day(now))
            _set_setting(conn, "backup_last_file", os.path.basename(path or ""))
            try:
                _set_setting(conn, "backup_last_size", os.path.getsize(path))
            except (OSError, TypeError):
                pass
            _set_setting(conn, "backup_last_status", "ok")
            _set_setting(conn, "backup_last_error", "")
        else:
            _set_setting(conn, "backup_last_status", "failed")
            _set_setting(conn, "backup_last_error", str(error)[:300])
            _set_setting(conn, "backup_last_failed_at", now)
        _set_setting(conn, "backup_last_how", "automatic" if auto else "manual")


def backup_state(conn):
    g = lambda k: get_setting(conn, k, "") or None
    return {"enabled": daily_setting(conn, "backup_auto_enabled"), "time": daily_setting(conn, "backup_time"),
            "keep": _backup_keep(), "folder": os.path.join(DATA_DIR, "backups"),
            "last_status": g("backup_last_status"), "last_ok_at": to_int(g("backup_last_ok_at")),
            "last_file": g("backup_last_file"), "last_size": to_int(g("backup_last_size")),
            "last_error": g("backup_last_error"), "last_failed_at": to_int(g("backup_last_failed_at")),
            "last_how": g("backup_last_how")}


def _backup_keep():
    try:
        return max(1, int(os.environ.get("BACKUP_KEEP", BACKUP_KEEP_DEFAULT)))
    except ValueError:
        return BACKUP_KEEP_DEFAULT


def backup_line(conn):
    b = backup_state(conn)
    if b["last_status"] == "failed":
        return f"Last backup: FAILED {format_tct(b['last_failed_at'])} TCT ({_notify_clean(b['last_error'], 120)})"
    if b["last_ok_at"]:
        size = f", {b['last_size'] / 1048576:.1f} MB" if b["last_size"] else ""
        return f"Last backup: ok {format_tct(b['last_ok_at'])} TCT ({b['last_how'] or 'manual'}{size})" + ("" if b["enabled"] else "; automatic backups are OFF")
    return "Last backup: none yet" + ("" if b["enabled"] else " (automatic backups are OFF)")


def run_backup(conn, now=None, auto=False):
    """One backup into DATA_DIR/backups with the result recorded. Returns (ok, path or error text)."""
    now = int(now or time.time())
    try:
        path, removed = backup_database(None)
    except Exception as e:
        record_backup_result(conn, now, error=f"{type(e).__name__}: {e}", auto=auto)
        return False, f"{type(e).__name__}: {e}"
    record_backup_result(conn, now, path=path, auto=auto)
    return True, path


def daily_backup_tick(conn, now):
    """The automatic daily backup: once a day after backup_time (TCT), skipped if a backup into DATA_DIR/backups already
    succeeded today; a failure is retried after an hour and alerted once a day."""
    if not daily_setting(conn, "backup_auto_enabled"):
        return None
    today = _utc_day(now)
    if get_setting(conn, "backup_last_ok_day") == today:
        return None
    if not _daily_due(now, daily_setting(conn, "backup_time"), get_setting(conn, "backup_auto_day")):
        return None
    if now < (to_int(get_setting(conn, "backup_retry_after", "0")) or 0):
        return None
    if not _claim_daily(conn, "backup_auto_day", now):
        return None
    ok, detail = run_backup(conn, now, auto=True)
    if ok:
        log.info("Daily backup written: %s", os.path.basename(detail))
        return "ok"
    log.warning("Daily backup failed: %s", detail)
    with conn:
        _set_setting(conn, "backup_auto_day", "")            # retry later today
        _set_setting(conn, "backup_retry_after", now + BACKUP_RETRY_AFTER)
    if get_setting(conn, "backup_fail_alert_day") != today:
        with conn:
            _set_setting(conn, "backup_fail_alert_day", today)
        _notify_now("backup", f"Daily database backup FAILED: {_notify_clean(detail, 300)}\n"
                              "It is retried in an hour. Check: venv/bin/python app.py backup")
    return "failed"


# ---- daily summary ------------------------------------------------------------------------------------------------
def daily_summary_data(conn, now=None):
    now = int(now or time.time())
    since = now - 86400
    one = lambda sql, *a: conn.execute(sql, a).fetchone()
    s = summary(conn, now)
    sold = one("""SELECT COUNT(*), COALESCE(SUM(premium), 0) FROM policies WHERE paid_at IS NOT NULL AND test_mode = 0
                  AND paid_at > ? AND paid_at <= ?""", since, now)
    filed = one("""SELECT COUNT(*) FROM claims c JOIN policies p ON p.id = c.policy_id WHERE p.test_mode = 0
                   AND c.created_at > ? AND c.created_at <= ?""", since, now)[0]
    paid = one("""SELECT COUNT(*), COALESCE(SUM(c.payout), 0) FROM claims c JOIN policies p ON p.id = c.policy_id
                  WHERE p.test_mode = 0 AND c.status = 'paid' AND c.paid_at > ? AND c.paid_at <= ?""", since, now)
    hj_paid = one("""SELECT COUNT(*), COALESCE(SUM(r.amount_xanax), 0) FROM policy_refunds r
                     JOIN policies p ON p.id = r.policy_id
                     WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL AND r.status = 'paid'
                       AND r.resolved_at > ? AND r.resolved_at <= ?""", since, now)
    try:
        rew_paid = one("""SELECT COUNT(*), COALESCE(SUM(amount_xanax), 0) FROM referral_rewards
                          WHERE status = 'paid' AND paid_at > ? AND paid_at <= ?""", since, now)
    except sqlite3.Error:
        rew_paid = (0, 0)
    denied = one("""SELECT COUNT(*) FROM claims c JOIN policies p ON p.id = c.policy_id WHERE p.test_mode = 0
                    AND c.status = 'rejected' AND c.reviewed_at > ? AND c.reviewed_at <= ?""", since, now)[0]
    exp = lambda a, b: one("""SELECT COUNT(*) FROM policies WHERE status = 'active' AND test_mode = 0 AND paid_at IS NOT NULL
                              AND end_time > ? AND end_time <= ?""", a, b)[0]
    return {"generated_at": now, "window_start": since,
            "sold_count": sold[0], "sold_premiums_xanax": sold[1], "active_policies": s["active_policies"],
            "claims_filed": filed,
            "claims_paid": paid[0] + hj_paid[0] + rew_paid[0],
            "xanax_paid_out": paid[1] + hj_paid[1] + rew_paid[1],
            "claims_denied": denied,
            "claims_to_pay": s["claims_to_pay"], "claims_to_pay_xanax": s["claims_to_pay_xanax"],
            "claims_needing_review": s["claims_needing_review"],
            "unmatched_open": s["unmatched_open"], "unmatched_open_xanax": s["unmatched_open_xanax"],
            "expiring_24h": exp(now, now + 86400), "expiring_48h": exp(now + 86400, now + 172800),
            "reserve": reserve_status(conn, now), "backup": backup_state(conn)}


def daily_summary_text(conn, now=None):
    d = daily_summary_data(conn, now)
    when = format_tct(d["generated_at"])
    lines = [f"OD Insurance daily summary - {when} TCT (last 24 hours)",
             f"New policies sold: {d['sold_count']} ({_fmt_x(d['sold_premiums_xanax'])} Xanax in premiums)",
             f"Active policies: {d['active_policies']}",
             f"Claims: {d['claims_filed']} filed, {d['claims_paid']} paid ({_fmt_x(d['xanax_paid_out'])} Xanax paid out), "
             f"{d['claims_denied']} denied",
             f"Open claims: {d['claims_to_pay']} to pay ({_fmt_x(d['claims_to_pay_xanax'])} Xanax), "
             f"{d['claims_needing_review']} need review",
             f"Unmatched payments open: {d['unmatched_open']} ({_fmt_x(d['unmatched_open_xanax'])} Xanax)",
             reserve_line(d["reserve"]),
             f"Policies expiring: {d['expiring_24h']} in the next 24h, {d['expiring_48h']} in 24-48h",
             backup_line(conn)]
    waiting = testimonials_pending_count(conn)   # t340u
    if waiting:
        lines.append(f"Testimonials waiting for review: {waiting} (private count for the owner; review them in the dashboard)")
    try:   # t341u
        v_views, v_unique = visitor_yesterday(conn)
        if v_views:
            lines.append(f"Visitors yesterday: {v_views} views, {v_unique} unique")
    except sqlite3.Error:
        pass
    lines.append("Details: owner dashboard, or venv/bin/python app.py summary")
    return "\n".join(lines)


def send_daily_summary(conn, now=None):
    """Send the summary now (synchronously). Respects the Discord master switch and NOTIFY_DISABLE=summary.
    Returns (ok, result code, message)."""
    url, source = discord_webhook()
    if not url:
        return False, "not_configured", ("Not sent: the Discord webhook set on this server is not a Discord webhook URL."
                                          if source == "invalid" else "Not sent: no Discord webhook is configured.")
    if not notify_switch_on(conn):
        return False, "switched_off", "Not sent: Discord alerts are switched OFF (master switch)."
    if not notify_kind_enabled("summary"):
        return False, "disabled", "Not sent: the summary alert type is disabled with NOTIFY_DISABLE."
    ok, detail = _discord_post(url, daily_summary_text(conn, now))
    if ok:
        with conn:
            _set_setting(conn, "summary_last_sent_at", int(now or time.time()))
        log.info("Daily summary sent (%s)", detail)
        return True, "sent", f"Summary sent to Discord ({detail})."
    log.warning("Daily summary failed: %s", detail)
    return False, "failed", f"Not sent: {detail}"


def daily_summary_tick(conn, now):
    if not daily_setting(conn, "summary_enabled"):
        return None
    if get_setting(conn, "summary_day") is None:
        # First run after installing: no surprise post during the deploy. If today's time has already passed, the first
        # summary goes out tomorrow (use "Send summary now" to see one straight away).
        first = _utc_day(now) if _minute_of_day(now) >= (_parse_hhmm(daily_setting(conn, "summary_time")) or 0) else ""
        with conn:
            _set_setting(conn, "summary_day", first)
        if first:
            return "first_day_skipped"
    if not _daily_due(now, daily_setting(conn, "summary_time"), get_setting(conn, "summary_day")):
        return None
    if not _claim_daily(conn, "summary_day", now):
        return None
    ok, code, msg = send_daily_summary(conn, now)
    return code


def daily_tick(now=None):
    """Called by the poller loop every minute: reserve reading + alert, daily backup, daily summary. Never raises."""
    if not _daily_lock.acquire(blocking=False):
        return None
    out = {}
    try:
        now = int(now or time.time())
        conn = db()
        try:
            for name, job in (("reserve", lambda: (refresh_reserve_inventory(conn, now), reserve_check_alert(conn, now))[1]),
                              ("backup", lambda: daily_backup_tick(conn, now)),
                              ("summary", lambda: daily_summary_tick(conn, now))):
                try:
                    out[name] = job()
                except Exception:
                    log.exception("Daily job '%s' failed", name)
                    out[name] = "error"
        finally:
            conn.close()
    finally:
        _daily_lock.release()
    return out


def daily_state(conn, now=None):
    now = int(now or time.time())
    return {"settings": {k: daily_setting(conn, k) for k in DAILY_SETTINGS},
            "labels": {k: v[2] for k, v in DAILY_SETTINGS.items()},
            "reserve": reserve_status(conn, now), "backup": backup_state(conn),
            "summary": {"enabled": daily_setting(conn, "summary_enabled"), "time": daily_setting(conn, "summary_time"),
                        "last_day": get_setting(conn, "summary_day") or None,
                        "last_sent_at": to_int(get_setting(conn, "summary_last_sent_at", ""))},
            "discord": notify_state(), "now": now}


def _daily_owner_problem():
    problem = require_owner()  # key is never stored or logged
    if problem and problem[1] == 403 and not isinstance(getattr(g, "key_access_error", None), KeyAccessError):
        return err("Only the owner can change these settings.", 403)
    return problem


def _daily_now_limited():
    t = time.time()
    with _notify_lock:
        _daily_hits[:] = [x for x in _daily_hits if t - x < DAILY_NOW_LIMIT[1]]
        if len(_daily_hits) >= DAILY_NOW_LIMIT[0]:
            return True
        _daily_hits.append(t)
    return False


@app.get("/api/admin/daily")
def admin_daily():
    """Owner-only: daily jobs state (backup, reserve vs threshold, summary)."""
    problem = _daily_owner_problem()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(dict(daily_state(conn), success=True))
    finally:
        conn.close()


@app.post("/api/admin/daily/settings")
def admin_daily_settings():
    """Owner-only: change daily-jobs settings. Body: {setting: value, ...} (keys of DAILY_SETTINGS)."""
    data = json_body()
    problem = _daily_owner_problem()
    if problem:
        return problem
    if not isinstance(data, dict) or not data:
        return err("Send the settings to change as JSON, e.g. {\"reserve_threshold\": 1000}.")
    conn = db()
    try:
        with conn:
            for k, v in data.items():
                ok, res = set_daily_setting(conn, k, v)
                if not ok:
                    conn.rollback()
                    return err(res)
        log.info("Daily settings changed from the dashboard: %s", ", ".join(sorted(data)))
        if any(k.startswith("reserve_") for k in data):
            reserve_check_alert(conn)
        return jsonify(dict(daily_state(conn), success=True, message="Saved."))
    finally:
        conn.close()


@app.post("/api/admin/daily/run")
def admin_daily_run():
    """Owner-only: run one job now. Body: {"job": "reserve" | "backup" | "summary" | "preview"}."""
    data = json_body() or {}
    problem = _daily_owner_problem()
    if problem:
        return problem
    job = data.get("job") if isinstance(data, dict) else None
    if job not in ("reserve", "backup", "summary", "preview"):
        return err("job must be reserve, backup, summary or preview.")
    conn = db()
    try:
        if job == "preview":
            return jsonify({"success": True, "text": daily_summary_text(conn)})
        if _daily_now_limited():
            return jsonify({"success": False, "result": "rate_limited", "message": "Too many requests. Please wait a minute and try again."}), 429
        if job == "reserve":
            stored = refresh_reserve_inventory(conn, force=True)
            reserve_check_alert(conn)
            st = reserve_status(conn)
            msg = ("Torn inventory read: " + _fmt_x(st["inventory"]["xanax"]) + " Xanax.") if stored else \
                  ("Torn inventory could not be read: " + (st["inventory"]["error"] or "unknown error") + ". Using: " + st["source_label"] + ".")
            out = {"success": stored, "message": msg}
        elif job == "backup":
            ok, detail = run_backup(conn)
            out = {"success": ok, "message": ("Backup written: " + os.path.basename(detail)) if ok else ("Backup failed: " + detail)}
        else:
            ok, code, msg = send_daily_summary(conn)
            out = {"success": ok, "result": code, "message": msg}
        out.update(daily_state(conn))
        return jsonify(out)
    finally:
        conn.close()


def cli_setting(args):
    conn = db()
    try:
        if not args:
            v = get_setting(conn, VISITOR_EXCLUDE_IPS_KEY, "") or ""   # t341u
            print(f"  {VISITOR_EXCLUDE_IPS_KEY:<24} {(v or '(not set)'):<10} IP addresses not counted as visitors (comma list; '' clears)")
            for k in DAILY_SETTINGS:
                v = daily_setting(conn, k)
                shown = ("on" if v else "off") if DAILY_SETTINGS[k][0] == "bool" else ("(not set)" if v is None else v)
                print(f"  {k:<24} {shown:<10} {DAILY_SETTINGS[k][2]}")
            return 0
        if len(args) == 2 and args[0] == VISITOR_EXCLUDE_IPS_KEY:   # t341u
            ok, res = clean_visitor_exclude_ips("" if args[1].strip().lower() in ("clear", "none") else args[1])
            if not ok:
                print(res)
                return 1
            with conn:
                _set_setting(conn, VISITOR_EXCLUDE_IPS_KEY, res)
            print(f"{VISITOR_EXCLUDE_IPS_KEY} = {res or '(cleared)'}")
            return 0
        if len(args) != 2:
            print("Usage: python app.py setting [<name> <value>]   (python app.py setting  lists them)")
            return 1
        with conn:
            ok, res = set_daily_setting(conn, args[0], args[1])
        if not ok:
            print(res)
            return 1
        print(f"{args[0]} = {('on' if res else 'off') if DAILY_SETTINGS[args[0]][0] == 'bool' else ('(cleared)' if res is None else res)}")
        if args[0].startswith("reserve_"):
            reserve_check_alert(conn)
            notify_wait()
        return 0
    finally:
        conn.close()


def cli_reserve(args):
    conn = db()
    try:
        if args and args[0] == "check":
            if refresh_reserve_inventory(conn, force=True):
                print("Torn inventory read.")
            else:
                print("Torn inventory not read: " + (get_setting(conn, "reserve_inventory_error", "") or "unknown error"))
            reserve_check_alert(conn)
            notify_wait()
        elif args:
            print("Usage: python app.py reserve [check]")
            return 1
        st = reserve_status(conn)
        print(reserve_line(st))
        inv = st["inventory"]
        print("  Torn inventory: " + (f"{_fmt_x(inv['xanax'])} Xanax, read {format_tct(inv['read_at'])} TCT" if inv["read_at"] else "never read")
              + (f"; last error {format_tct(inv['error_at'])} TCT: {inv['error']}" if inv["error"] else ""))
        m = st["manual"]
        print("  Manual count: " + (f"{_fmt_x(m['count'])} entered {format_tct(m['entered_at'])} TCT, now {_fmt_x(m['estimate'])}" if m["count"] is not None else "not set"))
        lg = st["ledger"]
        print(f"  Ledger estimate: {_fmt_x(lg['xanax'])} (received {_fmt_x(lg['received'])} - paid out {_fmt_x(lg['paid_out'])} - "
              f"refunded {_fmt_x(lg['refunded'])})")
        print(f"  Source setting: {st['preference']}; alerts {'on' if st['alerts_enabled'] else 'off'}; alert state {st['alert_state']}")
        return 0
    finally:
        conn.close()


def cli_daily(cmd, args):
    conn = db()
    try:
        if cmd == "daily-summary":
            if args not in ([], ["preview"], ["send"]):
                print("Usage: python app.py daily-summary [preview|send]")
                return 1
            if args == ["send"]:
                ok, code, msg = send_daily_summary(conn)
                print(msg)
                return 0 if ok else 1
            print(daily_summary_text(conn))
            return 0
        st = daily_state(conn)
        b, s = st["backup"], st["summary"]
        print(f"Automatic backup: {'ON' if b['enabled'] else 'OFF'} daily at {b['time']} TCT, keeps {b['keep']} in {b['folder']}")
        print("  " + backup_line(conn))
        print(f"Daily summary: {'ON' if s['enabled'] else 'OFF'} at {s['time']} TCT; last sent: "
              + (format_tct(s["last_sent_at"]) + " TCT" if s["last_sent_at"] else "never"))
        print(reserve_line(st["reserve"]))
        print("Discord: webhook " + ("configured" if st["discord"]["webhook_configured"] else "not configured")
              + ", alerts " + ("ON" if st["discord"]["alerts_enabled"] else "OFF"))
        return 0
    finally:
        conn.close()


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
        was_open, _ = get_sales(conn)
        if arg in ("on", "off"):
            set_sales(conn, arg == "on")
        sales_open, message = get_sales(conn)
        if arg in ("on", "off") and was_open != sales_open:
            notify_sales(conn, sales_open, "CLI")   # t293u
    conn.close()
    notify_wait(DISCORD_TIMEOUT + 2)   # t293u: let a sales alert finish before this short-lived CLI process exits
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
        if cmd == "stats":
            for k, v in owner_stats(conn, now).items():
                print(f"{k:24} {v}")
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
                      f"[{u['sender_id'] or '?'}] {u['qty'] or '?'}x {u['item']} msg={u['message']!r}: {u['reason']}"
                      + (f" -> policy #{u['policy_id']}" if u.get("policy_id") else ""))
            return 0
        if cmd == "forwards":   # t276u
            rows = list_forwarded(conn, "all" if rest[:1] == ["all"] else "open")
            print(f"{len(rows)} forwarded event(s)" + ("" if rest[:1] == ["all"] else " needing attention"))
            for r in rows:
                print(f"#{r['id']:<5} {r['outcome']:12} forwarded {_ts(r['event_time'])} by {r['sender_name']} "
                      f"[{r['sender_id'] or '?'}] OD {_ts(r['od_time']) if r['od_time'] else '?'} drug={r['drug'] or '?'}"
                      + (f" claim #{r['claim_id']}" if r["claim_id"] else "")
                      + (f" policy #{r['policy_id']}" if r["policy_id"] else ""))
                print(f"       {r['reason']}")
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
            # approve <id> [drug] [payout] [odx=on|off] [tier=N]
            drug = payout = odx = tier = None
            force = False
            for tok in rest[1:]:
                if tok.lower() in ("force", "--force"):   # t327u: confirms a payout override above the cap
                    force = True
                    continue
                if tok.lower().startswith("tier="):
                    tier = tok[5:]
                    continue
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
            return action_approve_claim(conn, to_int(rest[0]), now, drug, payout, odx, tier, force)
        if cmd == "credit-unmatched":
            # credit-unmatched <id> <policy_id|new|type:POLICY_TYPE> [--force] [note...]
            words = [w for w in rest[2:] if w != "--force"]
            typed = len(rest) >= 2 and rest[1].lower().startswith("type:")
            if len(rest) < 2 or to_int(rest[0]) is None or \
                    (not typed and rest[1].lower() != "new" and to_int(rest[1]) is None):
                print(CLI_USAGE)
                return 2
            conn.close()
            r = credit_unmatched_and_snapshot(to_int(rest[0]),
                                              None if typed or rest[1].lower() == "new" else to_int(rest[1]),
                                              create=typed or rest[1].lower() == "new", confirm="--force" in rest[2:],
                                              note=" ".join(words), via="cli",
                                              policy_type=rest[1][5:].strip().lower() if typed else None)
            print(r["message"] + (" Re-run with --force to confirm." if r["needs_confirm"] else ""))
            for w in r["warnings"]:
                print("  - " + w)
            conn = db()
            return 0 if r["ok"] else 1
        actions = {
            "pay": (1, lambda: action_pay_claim(conn, to_int(rest[0]), now)),
            "price": (2, lambda: action_set_claim_price(conn, to_int(rest[0]), rest[1], now)),
            "reject": (2, lambda: action_reject_claim(conn, to_int(rest[0]), " ".join(rest[1:]), now)),
            "deny": (2, lambda: action_reject_claim(conn, to_int(rest[0]), " ".join(rest[1:]), now)),
            "approve": (1, _approve),
            "refund-unmatched": (1, lambda: action_unmatched(conn, to_int(rest[0]), "refunded", " ".join(rest[1:]), now, "cli")),
            "ignore-unmatched": (1, lambda: action_unmatched(conn, to_int(rest[0]), "ignored", " ".join(rest[1:]), now, "cli")),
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
  pay <claim_id>                   mark a claim paid (records the current Xanax price for the stats)
  price <claim_id> <usd>           set/override the Xanax price ($ each) on a paid claim
  stats                            policies sold, claims by status, Xanax paid and its $ equivalent
  reject <claim_id> <reason>       deny a claim (alias: deny)
  deny <claim_id> <reason>         deny a claim
  approve <claim_id> [drug] [payout] [odx=on|off] [tier=N] [force]
                                   approve a claim that needs review
  unmatched [all]                  Xanax received that matched no policy
  refund-unmatched <id> [note]     mark an unmatched payment refunded
  ignore-unmatched <id> [note]     mark an unmatched payment ignored
  credit-unmatched <id> <policy_id|new|type:POLICY_TYPE> [--force] [note]
                                   credit an unmatched payment: activate the sender's pending/unpaid policy (like confirm),
                                   or `new` to create the policy from the payment (code + amount must be valid; Overdose X
                                   cannot be detected). --force confirms an amount/code mismatch or a create
  refunds                          rejected paid policies awaiting a refund
  refunded <policy_id>             mark a rejected policy refunded
  overdoses                        recent detected overdoses
  referral-payouts                 referral sweep + weekly payout job (queue whole-Xanax payouts; the poller runs it at Sunday 00:00 UTC; or by cron
                                   if the web process is not running; the background poller also runs it weekly)
  referral-report                  referral program metrics
  faction-report [days]            referred customers, policies, premiums, commissions, rewards and claims by faction
                                   (last N days; nothing = all time). Dashboard: Reports > Referrals by faction
  testimonials [pending|approved|rejected|all]
                                   list customer testimonials (default: waiting for review)
  testimonial approve|reject|delete <id>
                                   only approved testimonials are shown on the site
  visitors [days]                  visitor counter: daily page views and unique visitors, totals (t341u)
  visitors reset [--before YYYY-MM-DD] [--yes]
                                   delete visitor counts (asks for confirmation unless --yes)
  reports                          list owner reports and CSV exports
  backup [folder]                  copy the database now (SQLite online backup) into DATA_DIR/backups or [folder];
                                   keeps the newest BACKUP_KEEP copies (default 14)
  dupes                            list suspected duplicate claims (read-only)
  daily-status                     automatic backup, daily summary and reserve status (t337u)
  daily-summary [preview|send]     print the daily Discord summary, or send it now (respects the alerts switch)
  reserve [check]                  reserve vs threshold and its source; check = read the Torn inventory now
  setting [<name> <value>]         list or change: reserve_threshold <Xanax>, reserve_alerts_enabled on|off,
                                   reserve_source auto|inventory|manual|ledger, reserve_manual_count <Xanax>|clear,
                                   backup_auto_enabled on|off, backup_time HH:MM, summary_enabled on|off,
                                   summary_time HH:MM (times are TCT = UTC)
  report <name> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--csv file]
                                   print (or save) a report; also --q --type --status
                                   --claim-status --date-field --period"""

BACKUP_KEEP_DEFAULT = 14


def backup_database(dest_dir=None, keep=None, now=None):
    """t327u: consistent copy of the live database with SQLite's online backup API (safe while the server runs).
    Writes od_insurance_v2-YYYYMMDD-HHMMSSZ.db into dest_dir (default DATA_DIR/backups) and keeps only the newest
    copies there (BACKUP_KEEP, default 14). Returns (path, removed_files)."""
    dest_dir = dest_dir or os.path.join(DATA_DIR, "backups")
    if keep is None:
        try:
            keep = int(os.environ.get("BACKUP_KEEP", BACKUP_KEEP_DEFAULT))
        except ValueError:
            keep = BACKUP_KEEP_DEFAULT
    keep = max(1, keep)
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.datetime.fromtimestamp(now or time.time(), datetime.timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    base = os.path.splitext(os.path.basename(DB_PATH))[0]
    path = os.path.join(dest_dir, f"{base}-{stamp}.db")
    n = 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(dest_dir, f"{base}-{stamp}-{n}.db")
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(path + ".part")
    try:
        with dst:
            src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if ok != "ok":
        os.remove(path + ".part")
        raise RuntimeError(f"Backup failed its integrity check: {ok}")
    os.replace(path + ".part", path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    pat = re.compile(r"^" + re.escape(base) + r"-\d{8}-\d{6}Z(-\d+)?\.db$")
    mine = sorted((f for f in os.listdir(dest_dir) if pat.match(f)),
                  key=lambda f: (os.path.getmtime(os.path.join(dest_dir, f)), f))
    removed = []
    for f in mine[:-keep]:
        os.remove(os.path.join(dest_dir, f))
        removed.append(f)
    return path, removed


def _record_cli_backup(path, error):
    """t337u: a manual backup into DATA_DIR/backups counts as today's backup (the automatic one then skips today)."""
    try:
        conn = db()
        try:
            record_backup_result(conn, int(time.time()), path=path, error=None if error is None else f"{type(error).__name__}: {error}")
        finally:
            conn.close()
    except Exception:
        pass


def cli_backup(args):
    if len(args) > 1:
        sys.exit("Usage: python app.py backup [destination_folder]")
    try:
        path, removed = backup_database(args[0] if args else None)
    except (sqlite3.Error, OSError, RuntimeError) as e:
        print(f"Backup failed: {e}")
        if not args:
            _record_cli_backup(None, e)
        return 1
    if not args:
        _record_cli_backup(path, None)
    print(f"Backup written: {path} ({os.path.getsize(path):,} bytes)")
    if removed:
        print("Old backups removed: " + ", ".join(removed))
    return 0


def cli_dupes():
    """Read-only: list suspected duplicate claims (same player, same overdose). Changes nothing."""
    conn = sqlite3.connect(f"file:{urllib.parse.quote(DB_PATH)}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        groups = find_duplicate_claims(conn)
    finally:
        conn.close()
    if not groups:
        print("No suspected duplicate claims found.")
        return 0
    print(f"{len(groups)} group(s) of suspected duplicate claims (read-only; nothing was changed):")
    for grp in groups:
        paid = sum(1 for r in grp if r["status"] == "paid")
        print(f"\nPlayer {grp[0]['player_id']}: {len(grp)} claims for what looks like one overdose"
              + (f"  ** {paid} PAID **" if paid > 1 else ""))
        for r in grp:
            t = format_tct(r["od_time"]) + " TCT" if r["od_time"] else "no time"
            print(f"  claim #{r['id']}  policy #{r['policy_id']}  {r['status']}  source={r['source']}  od={t}"
                  f"  od_count={r['od_count']}  payout={r['payout']}")
    print("\nReview these in the owner dashboard. Deny a duplicate with: python app.py deny <claim_id> duplicate")
    return 0



# ---- t340u: referrals by faction (owner report + CLI) ----------------------------------------------------------------
FACTION_UNKNOWN_LABEL = "No faction / unknown"
FACTION_REPORT_COLUMNS = ("faction_id", "faction_name", "referred_customers", "policies", "premiums_xanax",
                          "commissions_credited_xanax", "rewards_paid_xanax", "rewards_queued_xanax",
                          "claims_paid", "claims_paid_xanax")


def player_factions(conn):
    """{player_id: (faction_id, faction_name)} from each player's newest policy that recorded a faction lookup.
    faction_id 0 (no faction) or no lookup at all = (None, None), reported as its own group."""
    out = {}
    for r in conn.execute("SELECT player_id, faction_id, faction_name FROM policies WHERE faction_id IS NOT NULL ORDER BY id"):
        fid = int(r["faction_id"] or 0)
        out[r["player_id"]] = (fid, r["faction_name"] or f"Faction {fid}") if fid > 0 else (None, None)
    return out


def _in_range(col, date_from, date_to, params):
    sql = ""
    if date_from is not None:
        sql += f" AND {col} >= ?"
        params.append(int(date_from))
    if date_to is not None:
        sql += f" AND {col} <= ?"
        params.append(int(date_to))
    return sql


def faction_referral_rows(conn, date_from=None, date_to=None):
    facs = player_factions(conn)
    groups = {}

    def g(player_id):
        fid, name = facs.get(player_id, (None, None))
        row = groups.get(fid)
        if row is None:
            row = groups[fid] = {"faction_id": fid, "faction_name": name or FACTION_UNKNOWN_LABEL, "referred_customers": 0,
                                 "policies": 0, "premiums_xanax": 0, "_comm": 0, "rewards_paid_xanax": 0,
                                 "rewards_queued_xanax": 0, "claims_paid": 0, "claims_paid_xanax": 0}
        return row

    params = []
    for r in conn.execute("SELECT referred_id FROM referrals WHERE 1 = 1" + _in_range("registered_at", date_from, date_to, params), params):
        g(r["referred_id"])["referred_customers"] += 1
    params = []
    for r in conn.execute(f"""SELECT p.player_id, p.premium FROM policies p JOIN referrals rf ON rf.referred_id = p.player_id
                              WHERE {REFERRAL_GENUINE_PAID_SQL}""" + _in_range("p.paid_at", date_from, date_to, params), params):
        row = g(r["player_id"])
        row["policies"] += 1
        row["premiums_xanax"] += int(r["premium"] or 0)
    params = []
    for r in conn.execute("SELECT referred_id, amount_hundredths FROM referral_commissions WHERE status = 'credited'"
                          + _in_range("created_at", date_from, date_to, params), params):
        g(r["referred_id"])["_comm"] += int(r["amount_hundredths"] or 0)
    params = []
    for r in conn.execute("SELECT player_id, amount_xanax FROM referral_rewards WHERE status = 'paid'"
                          + _in_range("paid_at", date_from, date_to, params), params):
        g(r["player_id"])["rewards_paid_xanax"] += int(r["amount_xanax"] or 0)
    params = []
    for r in conn.execute("SELECT player_id, amount_xanax FROM referral_rewards WHERE status = 'queued'"
                          + _in_range("created_at", date_from, date_to, params), params):
        g(r["player_id"])["rewards_queued_xanax"] += int(r["amount_xanax"] or 0)
    params = []
    for r in conn.execute("""SELECT p.player_id, c.payout FROM claims c JOIN policies p ON p.id = c.policy_id
                             JOIN referrals rf ON rf.referred_id = p.player_id
                             WHERE c.status = 'paid' AND p.test_mode = 0""" + _in_range("c.paid_at", date_from, date_to, params), params):
        row = g(r["player_id"])
        row["claims_paid"] += 1
        row["claims_paid_xanax"] += int(r["payout"] or 0)
    rows = []
    for row in groups.values():
        row["commissions_credited_xanax"] = fmt_hundredths(row.pop("_comm"))
        rows.append({k: row[k] for k in FACTION_REPORT_COLUMNS})
    rows.sort(key=lambda r: (r["faction_id"] is None, -r["premiums_xanax"], -r["referred_customers"], str(r["faction_name"]).lower()))
    return rows


def faction_referral_totals(rows):
    comm = sum(int(round(float(r["commissions_credited_xanax"]) * 100)) for r in rows)
    out = {"factions": len(rows)}
    for k in ("referred_customers", "policies", "premiums_xanax", "rewards_paid_xanax", "rewards_queued_xanax",
              "claims_paid", "claims_paid_xanax"):
        out[k] = sum(r[k] for r in rows)
    out["commissions_credited_xanax"] = fmt_hundredths(comm)
    return out


def cli_faction_report(args):
    """python app.py faction-report [days]   (no days = all time)"""
    if len(args) > 1 or (args and (not args[0].isdigit() or int(args[0]) <= 0)):
        print("Usage: python app.py faction-report [days]   (days = a whole number, e.g. 30; nothing = all time)")
        return 1
    now = int(time.time())
    conn = db()
    try:
        flt = {"date_from": now - int(args[0]) * 86400 if args else None, "date_to": None, "limit": None}
        report = build_report(conn, "faction_referrals", dict(parse_admin_filters({}, now=now), **flt), now)
    finally:
        conn.close()
    print(("Last %s days" % args[0]) if args else "All time")
    print(format_report_text(report), end="")
    return 0


# ---- t340u: customer testimonials ---------------------------------------------------------------------------------
# A customer with a verified Public or Custom key and at least one genuine paid policy may send one short plain-text
# testimonial at a time. Only the player id, the Torn name (from Torn, not from the form) and the show-name choice are
# stored, never the key. Nothing is public until the owner approves it. Public text is HTML-escaped by the server.
TESTIMONIAL_MIN_CHARS = 10
TESTIMONIAL_MAX_CHARS = 700
TESTIMONIAL_PUBLIC_LIMIT = 12
TESTIMONIAL_STATUSES = ("pending", "approved", "rejected")
TESTIMONIAL_NEEDS_KEY = "Validate your Public or Custom API Key to send a testimonial."
TESTIMONIAL_NOT_ELIGIBLE = "Testimonials can be sent once you have bought at least one policy."
TESTIMONIAL_PENDING = "You already have a testimonial waiting for review."
TESTIMONIAL_THANKS = "Thank you! Your testimonial will appear after review."
# t347u/t348u: in simple mode anyone may send a testimonial without a key or player ID. Every submission is saved as
# 'pending'; nothing is public until the owner approves it (no auto-approve path, no setting that skips review).
TESTIMONIAL_NAME_MAX = 40
TESTIMONIAL_IP_PER_DAY = 3
TESTIMONIAL_PENDING_CAP = 50
TESTIMONIAL_FULL = "Thanks! We have a lot of testimonials waiting for review right now. Please try again later."
TESTIMONIAL_IP_LIMIT = "You have already sent testimonials today. Please try again tomorrow."
TESTIMONIAL_NAME_ERROR = f"Names can be up to {TESTIMONIAL_NAME_MAX} characters, without links."
# t440u: attribution choices + required consent.
TESTIMONIAL_ATTRIBUTIONS = ("public", "limited", "anonymous")
TESTIMONIAL_ATTRIBUTION_ERROR = "Choose how your review should be shown: Public, Limited or Anonymous."
TESTIMONIAL_CONSENT_REQUIRED = "Please tick the consent box to agree that your review may be published on this site."


_TESTIMONIAL_TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS testimonials (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id   INTEGER,                           -- NULL for an unverified (simple mode) submission
            player_name TEXT,                              -- Torn name (verified) or the optional name typed in
            show_name   INTEGER NOT NULL DEFAULT 0,
            text        TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'pending',   -- pending / approved / rejected
            created_at  INTEGER NOT NULL,
            reviewed_at INTEGER,
            verified    INTEGER NOT NULL DEFAULT 1         -- 0 = sent without a key (t347u)
        );"""


def init_testimonial_schema(conn):
    conn.executescript(_TESTIMONIAL_TABLE_SQL + """
        CREATE TABLE IF NOT EXISTS testimonial_ip_hits (day TEXT NOT NULL, h TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_testimonial_ip_hits ON testimonial_ip_hits(day, h);
    """)
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(testimonials)")}
    if "verified" not in cols or cols["player_id"][3]:   # t347u: player_id was NOT NULL; rebuild once, keeping every row
        conn.executescript("""
            DROP INDEX IF EXISTS ux_testimonial_pending;
            DROP INDEX IF EXISTS idx_testimonial_status;
            ALTER TABLE testimonials RENAME TO testimonials_pre_t347;
        """ + _TESTIMONIAL_TABLE_SQL + """
            INSERT INTO testimonials (id, player_id, player_name, show_name, text, status, created_at, reviewed_at, verified)
                SELECT id, player_id, player_name, show_name, text, status, created_at, reviewed_at, 1 FROM testimonials_pre_t347;
            DROP TABLE testimonials_pre_t347;
        """)
    conn.executescript("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_testimonial_pending ON testimonials(player_id)
            WHERE status = 'pending' AND player_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_testimonial_status ON testimonials(status, created_at);
    """)
    # t440u: attribution (public / limited / anonymous) + consent. Legacy rows keep exactly what they showed before:
    # name shown -> 'limited' (name only; player IDs were never public before), name hidden -> 'anonymous'.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(testimonials)")}
    if "attribution" not in cols:
        conn.execute("ALTER TABLE testimonials ADD COLUMN attribution TEXT")
        conn.execute("UPDATE testimonials SET attribution = CASE WHEN show_name = 1 THEN 'limited' ELSE 'anonymous' END")
    _add_columns(conn, "testimonials", [("consent_given", "INTEGER NOT NULL DEFAULT 0"), ("consent_at", "INTEGER")])
    conn.execute("UPDATE testimonials SET attribution = CASE WHEN show_name = 1 THEN 'limited' ELSE 'anonymous' END \n                  WHERE attribution IS NULL OR attribution NOT IN ('public', 'limited', 'anonymous')")


def clean_testimonial_text(raw):
    """(text, None) or (None, error). Plain text only: control characters removed, whitespace collapsed, no links."""
    if not isinstance(raw, str):
        return None, f"Write your testimonial ({TESTIMONIAL_MIN_CHARS}-{TESTIMONIAL_MAX_CHARS} characters)."
    text = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]", " ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < TESTIMONIAL_MIN_CHARS or len(text) > TESTIMONIAL_MAX_CHARS:
        return None, f"Write your testimonial ({TESTIMONIAL_MIN_CHARS}-{TESTIMONIAL_MAX_CHARS} characters)."
    if re.search(r"https?://|www\.|\[url|<\s*a\s", text, re.I):
        return None, "Links are not allowed in testimonials."
    return text, None


def clean_testimonial_name(raw):
    """t347u: optional free-text name. (name or None, error or None)."""
    if raw is None or raw == "":
        return None, None
    if not isinstance(raw, str):
        return None, TESTIMONIAL_NAME_ERROR
    name = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]", " ", raw)
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return None, None
    if len(name) > TESTIMONIAL_NAME_MAX or re.search(r"https?://|www\.|\[url|<|>|\.(com|net|org|io|gg)\b", name, re.I):
        return None, TESTIMONIAL_NAME_ERROR
    return name, None


def testimonial_ip_hit(conn, ip, now):
    """t347u: per-IP daily limit without storing the IP: a hash of the visitor counter's daily random salt + the IP.
    Returns True when this IP has used up today's allowance; otherwise records the hit. Rows older than 2 days are purged."""
    today = _visitor_day(now)
    salt = conn.execute("SELECT salt FROM visitor_salts WHERE day = ?", (today,)).fetchone()
    if salt is None:
        conn.execute("INSERT OR IGNORE INTO visitor_salts (day, salt) VALUES (?, ?)", (today, _secrets.token_hex(16)))
        salt = conn.execute("SELECT salt FROM visitor_salts WHERE day = ?", (today,)).fetchone()
    h = hashlib.sha256((salt["salt"] + "|testimonial|" + str(ip or "")).encode("utf-8")).hexdigest()
    conn.execute("DELETE FROM testimonial_ip_hits WHERE day < ?", (_visitor_day_shift(today, -VISITOR_HASH_KEEP_DAYS),))
    n = conn.execute("SELECT COUNT(*) FROM testimonial_ip_hits WHERE day = ? AND h = ?", (today, h)).fetchone()[0]
    if n >= TESTIMONIAL_IP_PER_DAY:
        return True
    conn.execute("INSERT INTO testimonial_ip_hits (day, h, created_at) VALUES (?, ?, ?)", (today, h, now))
    return False


def testimonial_eligible(conn, player_id):
    return conn.execute(f"""SELECT 1 FROM policies p WHERE p.player_id = ? AND {REFERRAL_GENUINE_PAID_SQL} LIMIT 1""",
                        (player_id,)).fetchone() is not None


def testimonial_attribution(data, legacy_default):
    """t440u: (attribution, None) or (None, error). Missing -> legacy_default (older clients); invalid -> error."""
    raw = data.get("attribution")
    if raw is None or raw == "":
        return legacy_default, None
    if not isinstance(raw, str) or raw.strip().lower() not in TESTIMONIAL_ATTRIBUTIONS:
        return None, TESTIMONIAL_ATTRIBUTION_ERROR
    return raw.strip().lower(), None


def testimonials_pending_count(conn):
    try:
        return conn.execute("SELECT COUNT(*) FROM testimonials WHERE status = 'pending'").fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def public_testimonials(conn, limit=TESTIMONIAL_PUBLIC_LIMIT):
    rows = conn.execute("""SELECT id, player_id, player_name, show_name, text, created_at, verified, attribution FROM testimonials
                           WHERE status = 'approved'
                           ORDER BY COALESCE(reviewed_at, created_at) DESC, id DESC LIMIT ?""", (int(limit),)).fetchall()
    out = []
    for r in rows:
        attr = r["attribution"] if r["attribution"] in TESTIMONIAL_ATTRIBUTIONS else ("limited" if r["show_name"] else "anonymous")
        # t440u: public -> name + player ID; limited -> name only; anonymous -> no name. Hidden identifiers are never sent.
        show = attr in ("public", "limited") and bool(r["player_name"])
        item = {"id": r["id"], "text": html.escape(r["text"], quote=True),
                "name": html.escape(r["player_name"], quote=True) if show else None,
                "verified": bool(r["verified"]), "attribution": attr}
        if attr == "public" and show and r["verified"] and r["player_id"]:
            item["player_id"] = int(r["player_id"])
        item["date"] = datetime.datetime.fromtimestamp(r["created_at"], datetime.timezone.utc).strftime("%Y-%m-%d")
        out.append(item)
    return out


def testimonial_action(conn, tid, action, now=None):
    """approve / reject / delete. Returns (ok, message)."""
    now = int(now if now is not None else time.time())
    row = conn.execute("SELECT * FROM testimonials WHERE id = ?", (tid,)).fetchone()
    if row is None:
        return False, f"Testimonial #{tid} not found."
    if action == "delete":
        conn.execute("DELETE FROM testimonials WHERE id = ?", (tid,))
        return True, f"Testimonial #{tid} deleted."
    status = {"approve": "approved", "reject": "rejected"}.get(action)
    if status is None:
        return False, "Action must be approve, reject or delete."
    conn.execute("UPDATE testimonials SET status = ?, reviewed_at = ? WHERE id = ?", (status, now, tid))
    return True, f"Testimonial #{tid} {status}."


def list_testimonials(conn, status="pending", limit=200):
    if status not in TESTIMONIAL_STATUSES + ("all",):
        raise ValueError("status must be pending, approved, rejected or all")
    where, params = ("", []) if status == "all" else ("WHERE status = ?", [status])
    rows = conn.execute(f"SELECT * FROM testimonials {where} ORDER BY id DESC LIMIT ?", params + [int(limit)]).fetchall()
    return [{"id": r["id"], "player_id": r["player_id"], "player_name": r["player_name"], "show_name": bool(r["show_name"]),
             "text": r["text"], "status": r["status"], "created_at": r["created_at"], "reviewed_at": r["reviewed_at"],
             "verified": bool(r["verified"]),
             "attribution": r["attribution"] if r["attribution"] in TESTIMONIAL_ATTRIBUTIONS else ("limited" if r["show_name"] else "anonymous"),
             "consent_given": bool(r["consent_given"]), "consent_at": r["consent_at"]}
            for r in rows]


@app.get("/api/testimonials")
def testimonials_public():
    """Approved testimonials only (text and name HTML-escaped here). Empty list = the page hides the section."""
    conn = db()
    try:
        return jsonify({"testimonials": public_testimonials(conn)})
    finally:
        conn.close()


@app.post("/api/testimonials/submit")
def testimonial_submit():
    """Body: {api_key, text, show_name}. The key is verified with Torn and never stored or logged.
    t347u: in simple mode no key: {text, name?, website (honeypot)}. Always saved as pending for owner review."""
    data = json_body()
    if data is None:
        return err("Request body must be JSON.")
    conn = db()
    try:
        simple = bool(daily_setting(conn, "simple_mode"))
    finally:
        conn.close()
    if simple:
        return testimonial_submit_open(data)
    key = data.get("api_key")
    if not isinstance(key, str) or not key.strip():
        return err(TESTIMONIAL_NEEDS_KEY, 401)
    try:
        player_id, name, _odx, _faction = torn_user(key)
    except TornError as e:
        return err(str(e), torn_error_status(e))
    limited = rate_limit_player("testimonial", player_id)
    if limited:
        return limited
    text, problem = clean_testimonial_text(data.get("text"))
    if problem:
        return err(problem)
    show = parse_bool(data.get("show_name"))
    # t440u: attribution + consent are required from the review form. Older clients that only send show_name keep their
    # old meaning (ticked -> name shown = limited, unticked -> anonymous) but still must give consent.
    attribution, problem = testimonial_attribution(data, "limited" if show else "anonymous")
    if problem:
        return err(problem)
    if not parse_bool(data.get("consent")):
        return err(TESTIMONIAL_CONSENT_REQUIRED)
    show = attribution in ("public", "limited")
    now = int(time.time())
    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not testimonial_eligible(conn, player_id):
            conn.rollback()
            return err(TESTIMONIAL_NOT_ELIGIBLE, 403)
        if conn.execute("SELECT 1 FROM testimonials WHERE player_id = ? AND status = 'pending'", (player_id,)).fetchone():
            conn.rollback()
            return err(TESTIMONIAL_PENDING, 409)
        cur = conn.execute("""INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, attribution,
                                                        consent_given, consent_at) VALUES (?, ?, ?, ?, 'pending', ?, ?, 1, ?)""",
                           (player_id, str(name or "")[:60] or None, int(show), text, now, attribution, now))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return err(TESTIMONIAL_PENDING, 409)
    finally:
        conn.close()
    log.info("Testimonial #%s received from player %s (waiting for review)", cur.lastrowid, player_id)
    return jsonify({"success": True, "message": TESTIMONIAL_THANKS})


def testimonial_submit_open(data):
    """t347u: unverified submission (simple mode). No key, no player ID. Anti-spam: honeypot, 10-700 characters, no
    links, 3 per IP per day (hashed, no IP stored), at most TESTIMONIAL_PENDING_CAP waiting. Always 'pending'."""
    if str(data.get("website") or "").strip():
        log.info("Testimonial honeypot filled: ignored")
        return jsonify({"success": True, "message": TESTIMONIAL_THANKS})   # looks normal to a bot; nothing is stored
    text, problem = clean_testimonial_text(data.get("text"))
    if problem:
        return err(problem)
    name, problem = clean_testimonial_name(data.get("name"))
    if problem:
        return err(problem)
    # t440u: unverified submissions have no Torn ID, so 'public' shows the typed name only (same as 'limited').
    # Older clients without attribution: name typed -> limited, no name -> anonymous. Consent is always required.
    attribution, problem = testimonial_attribution(data, "limited" if name else "anonymous")
    if problem:
        return err(problem)
    if not parse_bool(data.get("consent")):
        return err(TESTIMONIAL_CONSENT_REQUIRED)
    if attribution == "anonymous":
        name = None
    now = int(time.time())
    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if testimonials_pending_count(conn) >= TESTIMONIAL_PENDING_CAP:
            conn.rollback()
            return err(TESTIMONIAL_FULL, 503)
        if testimonial_ip_hit(conn, client_ip(), now):
            conn.commit()
            return err(TESTIMONIAL_IP_LIMIT, 429)
        cur = conn.execute("""INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, verified,
                                                        attribution, consent_given, consent_at)
                              VALUES (NULL, ?, ?, ?, 'pending', ?, 0, ?, 1, ?)""",
                           (name, int(bool(name)) if attribution != "anonymous" else 0, text, now, attribution, now))
        conn.commit()
    finally:
        conn.close()
    log.info("Testimonial #%s received (unverified, waiting for review)", cur.lastrowid)
    return jsonify({"success": True, "message": TESTIMONIAL_THANKS})


@app.route("/api/admin/testimonials", methods=["GET", "POST"])
def admin_testimonials():
    problem = require_owner()
    if problem:
        return problem
    status = str(request.args.get("status") or "pending").strip().lower()
    conn = db()
    try:
        try:
            items = list_testimonials(conn, status)
        except ValueError as e:
            return err(str(e))
        return jsonify({"success": True, "status": status, "items": items, "pending": testimonials_pending_count(conn)})
    finally:
        conn.close()


@app.post("/api/admin/testimonials/<int:tid>/<action>")
def admin_testimonial_action(tid, action):
    problem = require_owner()
    if problem:
        return problem
    if action not in ("approve", "reject", "delete"):
        return err("Not found", 404)
    conn = db()
    try:
        with conn:
            ok, msg = testimonial_action(conn, tid, action)
    finally:
        conn.close()
    if ok:
        log.info("Testimonial #%s: %s (dashboard)", tid, action)
    return jsonify({"success": ok, "message": msg}), (200 if ok else 404)


def cli_testimonials(cmd, args):
    conn = db()
    try:
        if cmd == "testimonials":
            status = args[0] if args else "pending"
            try:
                items = list_testimonials(conn, status)
            except ValueError:
                print("Usage: python app.py testimonials [pending|approved|rejected|all]")
                return 1
            if not items:
                print(f"No {status if status != 'all' else ''} testimonials.".replace("  ", " "))
            for t in items:
                who = ((t["player_name"] or "?") + f" [{t['player_id']}]" + (" (name shown)" if t["show_name"] else " (name hidden)")
                       if t["verified"] else (t["player_name"] or "(no name)") + " (unverified)")
                print(f"#{t['id']}  {t['status']}  {format_tct(t['created_at'])} TCT  {who}\n    {t['text']}")
            return 0
        if len(args) != 2 or args[0] not in ("approve", "reject", "delete") or not args[1].isdigit():
            print("Usage: python app.py testimonial approve|reject|delete <id>")
            return 1
        with conn:
            ok, msg = testimonial_action(conn, int(args[1]), args[0])
        print(msg)
        return 0 if ok else 1
    finally:
        conn.close()


# ---- t341u: server-side visitor counter ------------------------------------------------------------------------------------
# Counts loads of the main page (GET /) on the server: no JavaScript, no third party, no cookies for normal visitors.
# Per UTC (TCT) day: page views and daily unique visitors. A unique visitor is recognised within one day by a hash of a
# daily random salt + client IP (after ProxyFix / TRUSTED_PROXIES) + user agent. Raw IPs and user agents are never stored;
# the hashes and salts are purged after 2 days. Only the daily totals are kept long-term.
# The owner is not counted when the browser carries a valid owner-exclusion cookie (set on a successful owner dashboard
# login, or with "Exclude this browser"), or when the resolved client IP is in the visitor_exclude_ips setting.
import ipaddress

VISITOR_COOKIE = "od_visitor_skip"
VISITOR_COOKIE_MAX_AGE = 365 * 86400
VISITOR_BOT_WORDS = ("bot", "crawl", "spider", "slurp", "curl", "wget", "python-requests", "headless", "monitor", "uptime")
VISITOR_HASH_KEEP_DAYS = 2
VISITOR_EXCLUDE_IPS_KEY = "visitor_exclude_ips"
VISITOR_REPORT_COLUMNS = ("day", "page_views", "daily_unique_visitors")


def init_visitor_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS visitor_days (
            day TEXT PRIMARY KEY, views INTEGER NOT NULL DEFAULT 0, uniques INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS visitor_salts (day TEXT PRIMARY KEY, salt TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS visitor_hashes (day TEXT NOT NULL, h TEXT NOT NULL, PRIMARY KEY (day, h));
        CREATE TABLE IF NOT EXISTS visitor_owner_tokens (
            token_hash TEXT PRIMARY KEY, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
    """)


def _visitor_day(ts):
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


def _visitor_day_shift(day, delta):
    d = datetime.datetime.strptime(day, "%Y-%m-%d") + datetime.timedelta(days=delta)
    return d.strftime("%Y-%m-%d")


def visitor_is_bot(ua):
    ua = (ua or "").strip().lower()
    return not ua or any(w in ua for w in VISITOR_BOT_WORDS)


def _visitor_token_hash(token):
    return hashlib.sha256(("od-visitor-skip|" + token).encode("utf-8")).hexdigest()


def visitor_cookie_valid(conn, token, now=None):
    token = str(token or "")
    if not token or len(token) > 128:
        return False
    now = int(now or time.time())
    r = conn.execute("SELECT 1 FROM visitor_owner_tokens WHERE token_hash = ? AND expires_at > ?",
                     (_visitor_token_hash(token), now)).fetchone()
    return r is not None


def visitor_new_owner_token(conn, now=None):
    """Create a random exclusion token (unrelated to the owner key); only its hash is stored. Returns the token."""
    now = int(now or time.time())
    token = _secrets.token_urlsafe(32)
    conn.execute("DELETE FROM visitor_owner_tokens WHERE expires_at <= ?", (now,))
    conn.execute("INSERT INTO visitor_owner_tokens (token_hash, created_at, expires_at) VALUES (?, ?, ?)",
                 (_visitor_token_hash(token), now, now + VISITOR_COOKIE_MAX_AGE))
    return token


def visitor_set_cookie(resp, token):
    resp.set_cookie(VISITOR_COOKIE, token, max_age=VISITOR_COOKIE_MAX_AGE, httponly=True, secure=bool(request.is_secure),
                    samesite="Lax", path="/")
    return resp


def visitor_excluded_ips(conn):
    raw = get_setting(conn, VISITOR_EXCLUDE_IPS_KEY, "") or ""
    out = []
    for part in str(raw).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(ipaddress.ip_address(part).compressed)
        except ValueError:
            continue
    return out


def visitor_ip_excluded(conn, ip):
    try:
        me = ipaddress.ip_address(str(ip or "").strip()).compressed
    except ValueError:
        return False
    return me in visitor_excluded_ips(conn)


def clean_visitor_exclude_ips(raw):
    """Validate a comma list of IP addresses. Returns (ok, normalised string or error)."""
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        return False, "visitor_exclude_ips must be a comma-separated list of IP addresses."
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            v = ipaddress.ip_address(part).compressed
        except ValueError:
            return False, "Not an IP address: %s" % part[:60]
        if v not in out:
            out.append(v)
    if len(out) > 50:
        return False, "At most 50 IP addresses."
    return True, ", ".join(out)


def visitor_purge(conn, today):
    cutoff = _visitor_day_shift(today, -VISITOR_HASH_KEEP_DAYS)
    conn.execute("DELETE FROM visitor_hashes WHERE day < ?", (cutoff,))
    conn.execute("DELETE FROM visitor_salts WHERE day < ?", (cutoff,))
    conn.execute("DELETE FROM visitor_owner_tokens WHERE expires_at <= ?", (int(time.time()),))


def visitor_record(conn, ip, ua, cookie_token=None, now=None):
    """Count one main-page load unless it is a bot or the owner. Returns True when counted."""
    now = int(now or time.time())
    today = _visitor_day(now)
    if visitor_is_bot(ua):
        return False
    if cookie_token and visitor_cookie_valid(conn, cookie_token, now):
        return False
    if visitor_ip_excluded(conn, ip):
        return False
    salt = conn.execute("SELECT salt FROM visitor_salts WHERE day = ?", (today,)).fetchone()
    if salt is None:
        conn.execute("INSERT OR IGNORE INTO visitor_salts (day, salt) VALUES (?, ?)", (today, _secrets.token_hex(16)))
        salt = conn.execute("SELECT salt FROM visitor_salts WHERE day = ?", (today,)).fetchone()
    h = hashlib.sha256((salt["salt"] + "|" + str(ip or "") + "|" + str(ua or "")).encode("utf-8")).hexdigest()
    cur = conn.execute("INSERT OR IGNORE INTO visitor_hashes (day, h) VALUES (?, ?)", (today, h))
    new = 1 if cur.rowcount == 1 else 0
    conn.execute("""INSERT INTO visitor_days (day, views, uniques) VALUES (?, 1, ?)
                    ON CONFLICT(day) DO UPDATE SET views = views + 1, uniques = uniques + ?""", (today, new, new))
    visitor_purge(conn, today)
    return True


def count_visitor(resp):
    """Called after GET / is served. Never breaks the page."""
    try:
        if request.method != "GET" or resp.status_code != 200:
            return resp
        conn = db()
        try:
            with conn:
                visitor_record(conn, client_ip(), request.headers.get("User-Agent", ""),
                               request.cookies.get(VISITOR_COOKIE))
        finally:
            conn.close()
    except Exception:
        log.warning("Visitor counter: could not record a page view")   # no IP, no user agent in the log
    return resp


def visitor_rows(conn, date_from=None, date_to=None):
    sql = "SELECT day, views, uniques FROM visitor_days WHERE 1=1"
    args = []
    if date_from is not None:
        sql += " AND day >= ?"
        args.append(_visitor_day(date_from))
    if date_to is not None:
        sql += " AND day <= ?"
        args.append(_visitor_day(date_to))
    sql += " ORDER BY day DESC"
    return [{"day": r["day"], "page_views": r["views"], "daily_unique_visitors": r["uniques"]}
            for r in conn.execute(sql, args)]


def visitor_totals(conn, now=None):
    """Totals for today, last 7 days, last 30 days (UTC days, including today) and all time."""
    now = int(now or time.time())
    today = _visitor_day(now)

    def span(start):
        q = "SELECT COALESCE(SUM(views), 0) v, COALESCE(SUM(uniques), 0) u FROM visitor_days"
        r = conn.execute(q + (" WHERE day >= ?" if start else ""), (start,) if start else ()).fetchone()
        return {"page_views": r["v"], "daily_unique_visitors": r["u"]}

    return {"today": span(today), "last_7_days": span(_visitor_day_shift(today, -6)),
            "last_30_days": span(_visitor_day_shift(today, -29)), "all_time": span(None)}


def visitor_yesterday(conn, now=None):
    y = _visitor_day_shift(_visitor_day(int(now or time.time())), -1)
    r = conn.execute("SELECT views, uniques FROM visitor_days WHERE day = ?", (y,)).fetchone()
    return (r["views"], r["uniques"]) if r else (0, 0)


def visitor_reset(conn, before=None):
    """Delete visitor counts (all, or days before YYYY-MM-DD). Returns number of days deleted."""
    if before:
        n = conn.execute("SELECT COUNT(*) FROM visitor_days WHERE day < ?", (before,)).fetchone()[0]
        conn.execute("DELETE FROM visitor_days WHERE day < ?", (before,))
        conn.execute("DELETE FROM visitor_hashes WHERE day < ?", (before,))
        conn.execute("DELETE FROM visitor_salts WHERE day < ?", (before,))
    else:
        n = conn.execute("SELECT COUNT(*) FROM visitor_days").fetchone()[0]
        conn.execute("DELETE FROM visitor_days")
        conn.execute("DELETE FROM visitor_hashes")
        conn.execute("DELETE FROM visitor_salts")
    return n


def _visitor_bearer_only():
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer ") or not auth[7:].strip():
        return err("Owner authentication required.", 401)
    return require_owner()


def _visitor_valid_day(s):
    try:
        datetime.datetime.strptime(str(s), "%Y-%m-%d")
        return len(str(s)) == 10
    except ValueError:
        return False


def _visitor_exclusion_state(conn):
    return {"browser_excluded": visitor_cookie_valid(conn, request.cookies.get(VISITOR_COOKIE)),
            "exclude_ips": ", ".join(visitor_excluded_ips(conn)),
            "current_ip": client_ip(),
            "current_ip_excluded": visitor_ip_excluded(conn, client_ip())}


def visitor_period_summary(conn, now=None):
    """t343u: owner Overview tiles. Page views and daily unique visitors for today, this week (from Monday 00:00 TCT)
    and this month (from the 1st 00:00 TCT), plus yesterday (t406u), last month and this year (t407u/t408u). Owner-excluded and bot visits were never counted."""
    now = int(now or time.time())
    d = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    starts = {"today": d, "week": d - datetime.timedelta(days=d.weekday()), "month": d.replace(day=1)}
    out = {}
    for key, start in starts.items():
        r = conn.execute("SELECT COALESCE(SUM(views), 0) v, COALESCE(SUM(uniques), 0) u FROM visitor_days WHERE day >= ?",
                         (start.strftime("%Y-%m-%d"),)).fetchone()
        out[key] = {"views": r["v"], "unique": r["u"], "since": start.strftime("%Y-%m-%d")}
    y = d - datetime.timedelta(days=1)   # t406u: yesterday, same TCT/UTC day boundary and counting as today
    r = conn.execute("SELECT COALESCE(SUM(views), 0) v, COALESCE(SUM(uniques), 0) u FROM visitor_days WHERE day = ?",
                     (y.strftime("%Y-%m-%d"),)).fetchone()
    out["yesterday"] = {"views": r["v"], "unique": r["u"], "since": y.strftime("%Y-%m-%d")}
    month_start = d.replace(day=1)   # t407u: last month = the full previous calendar month (TCT/UTC)
    lm_end = month_start - datetime.timedelta(days=1)
    lm_start = lm_end.replace(day=1)
    r = conn.execute("""SELECT COALESCE(SUM(views), 0) v, COALESCE(SUM(uniques), 0) u FROM visitor_days
                        WHERE day >= ? AND day <= ?""",
                     (lm_start.strftime("%Y-%m-%d"), lm_end.strftime("%Y-%m-%d"))).fetchone()
    out["last_month"] = {"views": r["v"], "unique": r["u"], "since": lm_start.strftime("%Y-%m-%d")}
    year_start = d.replace(month=1, day=1)   # t408u: this year = Jan 1 through today (TCT/UTC)
    r = conn.execute("SELECT COALESCE(SUM(views), 0) v, COALESCE(SUM(uniques), 0) u FROM visitor_days WHERE day >= ?",
                     (year_start.strftime("%Y-%m-%d"),)).fetchone()
    out["year"] = {"views": r["v"], "unique": r["u"], "since": year_start.strftime("%Y-%m-%d")}
    out["generated_at"] = now
    out["updated_tct"] = time.strftime("%H:%M", time.gmtime(now))
    return out


@app.get("/api/admin/visitors/summary")
def admin_visitor_summary():
    problem = _visitor_bearer_only()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(dict(visitor_period_summary(conn), success=True))
    finally:
        conn.close()


@app.get("/api/admin/visitors/exclusion")
def admin_visitor_exclusion():
    problem = _visitor_bearer_only()
    if problem:
        return problem
    conn = db()
    try:
        return jsonify(dict(_visitor_exclusion_state(conn), success=True))
    finally:
        conn.close()


@app.post("/api/admin/visitors/exclude")
def admin_visitor_exclude():
    """Exclude this browser: sets the exclusion cookie (1 year)."""
    problem = _visitor_bearer_only()
    if problem:
        return problem
    conn = db()
    try:
        token = None
        with conn:
            if not visitor_cookie_valid(conn, request.cookies.get(VISITOR_COOKIE)):
                token = visitor_new_owner_token(conn)
        resp = jsonify(dict(_visitor_exclusion_state(conn), browser_excluded=True, success=True,
                            message="This browser is now excluded from the visitor count."))
        return visitor_set_cookie(resp, token) if token else resp
    finally:
        conn.close()


@app.post("/api/admin/visitors/include")
def admin_visitor_include():
    """Stop excluding this browser: forgets the token and clears the cookie."""
    problem = _visitor_bearer_only()
    if problem:
        return problem
    conn = db()
    try:
        tok = request.cookies.get(VISITOR_COOKIE)
        with conn:
            if tok:
                conn.execute("DELETE FROM visitor_owner_tokens WHERE token_hash = ?", (_visitor_token_hash(str(tok)),))
        resp = jsonify(dict(_visitor_exclusion_state(conn), browser_excluded=False, success=True,
                            message="This browser is counted again."))
        resp.delete_cookie(VISITOR_COOKIE, path="/", httponly=True, secure=bool(request.is_secure), samesite="Lax")
        return resp
    finally:
        conn.close()


@app.post("/api/admin/visitors/exclude-ips")
def admin_visitor_exclude_ips():
    problem = _visitor_bearer_only()
    if problem:
        return problem
    data = json_body() or {}
    ok, res = clean_visitor_exclude_ips(data.get("ips", ""))
    if not ok:
        return err(res)
    conn = db()
    try:
        with conn:
            _set_setting(conn, VISITOR_EXCLUDE_IPS_KEY, res)
        log.info("Visitor counter: excluded IP list changed from the dashboard (%d address(es))",
                 len(res.split(", ")) if res else 0)
        return jsonify(dict(_visitor_exclusion_state(conn), success=True, message="Saved."))
    finally:
        conn.close()


@app.post("/api/admin/visitors/reset")
def admin_visitor_reset():
    """Body: {confirm: true, before?: YYYY-MM-DD}. Deletes counts, optionally only days before a date."""
    problem = _visitor_bearer_only()
    if problem:
        return problem
    data = json_body() or {}
    if data.get("confirm") is not True:
        return err("Confirm the reset first.")
    before = str(data.get("before") or "").strip() or None
    if before and not _visitor_valid_day(before):
        return err("The date must be YYYY-MM-DD.")
    conn = db()
    try:
        with conn:
            n = visitor_reset(conn, before)
    finally:
        conn.close()
    log.info("Visitor counter reset from the dashboard (%d day(s) deleted%s)", n, ", before " + before if before else "")
    return jsonify({"success": True, "deleted_days": n,
                    "message": "Visitor counts reset (%d day(s) deleted%s)." % (n, ", before " + before if before else "")})


def cli_visitors(args):
    """python app.py visitors [days] | visitors reset [--before YYYY-MM-DD] [--yes]"""
    usage = "Usage: python app.py visitors [days]   |   python app.py visitors reset [--before YYYY-MM-DD] [--yes]"
    now = int(time.time())
    if args and args[0] == "reset":
        rest = args[1:]
        before, yes = None, False
        while rest:
            a = rest.pop(0)
            if a == "--yes":
                yes = True
            elif a == "--before" and rest:
                before = rest.pop(0)
            else:
                print(usage)
                return 1
        if before and not _visitor_valid_day(before):
            print("The date must be YYYY-MM-DD.")
            return 1
        what = ("visitor counts before " + before) if before else "ALL visitor counts"
        if not yes:
            try:
                ans = input("Delete %s? This cannot be undone. Type yes to confirm: " % what)
            except EOFError:
                ans = ""
            if ans.strip().lower() != "yes":
                print("Not reset.")
                return 1
        conn = db()
        try:
            with conn:
                n = visitor_reset(conn, before)
        finally:
            conn.close()
        print("Visitor counts reset (%d day(s) deleted)." % n)
        return 0
    if len(args) > 1 or (args and (not args[0].isdigit() or int(args[0]) <= 0)):
        print(usage)
        return 1
    conn = db()
    try:
        flt = None
        if args:
            flt = int(datetime.datetime.strptime(_visitor_day_shift(_visitor_day(now), -(int(args[0]) - 1)), "%Y-%m-%d")
                      .replace(tzinfo=datetime.timezone.utc).timestamp())
        rows = visitor_rows(conn, flt, None)
        tot = visitor_totals(conn, now)
        n_ips = len(visitor_excluded_ips(conn))
    finally:
        conn.close()
    print(("Visitors, last %s day(s) (UTC/TCT days)" % args[0]) if args else "Visitors, all time (UTC/TCT days)")
    print("  %-12s %10s %22s" % ("day", "page_views", "daily_unique_visitors"))
    for r in rows:
        print("  %-12s %10d %22d" % (r["day"], r["page_views"], r["daily_unique_visitors"]))
    if not rows:
        print("  (no visits recorded)")
    print("  %-12s %10d %22d" % ("total", sum(r["page_views"] for r in rows), sum(r["daily_unique_visitors"] for r in rows)))
    for key, label in (("today", "Today"), ("last_7_days", "Last 7 days"), ("last_30_days", "Last 30 days"), ("all_time", "All time")):
        print("  %-13s %d views, %d daily unique visitors" % (label + ":", tot[key]["page_views"], tot[key]["daily_unique_visitors"]))
    print("  Excluded IPs: %d configured" % n_ips)
    return 0



OPEN_MANUAL_LOYALTY_KEY = "migration_open_manual_claim_loyalty_claim_time_v1"


def recheck_open_manual_claim_loyalty(conn):
    """One-time startup fix (OIB-146): manual, forwarded and Claim Bot claims used to judge the loyalty bonus at the
    overdose time instead of the claim time. Re-price still-open (not yet paid or denied) claims from those paths at
    their filing time (created_at), keeping the stored drug, tier and any Overdose X decision. Claims whose payout the
    owner overrode, and paid / denied claims, are never changed. Runs once (settings flag)."""
    key = OPEN_MANUAL_LOYALTY_KEY
    if get_setting(conn, key):
        return None
    changed = []
    rows = conn.execute("""SELECT * FROM claims WHERE status IN ('pending', 'needs_review')
                           AND source IN ('manual', 'forward') AND payout IS NOT NULL""").fetchall()
    for c in rows:
        try:
            bd = json.loads(c["payout_json"]) if c["payout_json"] else None
        except (TypeError, ValueError):
            bd = None
        if not isinstance(bd, dict) or bd.get("override") is not None:
            continue
        pol = conn.execute("SELECT * FROM policies WHERE id = ?", (c["policy_id"],)).fetchone()
        if pol is None or not c["drug"]:
            continue
        odx = bd.get("odx_override")
        tier = bd.get("tier") if pol["policy_type"] in PAYOUT_TIERS else None
        if pol["policy_type"] in PAYOUT_TIERS and tier is None and c["status"] == "pending":
            continue   # approved with a payout but no tier: leave the owner's decision alone
        try:
            total, new_bd = calc_payout(conn, pol, c["drug"], c["created_at"], odx=odx, tier=tier)
        except Exception:
            continue
        if "odx_check" in bd:
            new_bd["odx_check"] = bd["odx_check"]
        if int(total) == int(c["payout"]) and new_bd.get("loyalty_bonus") == bd.get("loyalty_bonus"):
            continue
        conn.execute("UPDATE claims SET payout = ?, payout_json = ? WHERE id = ? AND status IN ('pending', 'needs_review')",
                     (total, json.dumps(new_bd), c["id"]))
        stamp_claim(conn, c["id"])
        changed.append((c["id"], c["payout"], total))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(int(time.time()))))
    if changed:
        log.info("Loyalty at claim time: re-priced %d open manual/forwarded claim(s): %s", len(changed),
                 ", ".join("#%d %s -> %s" % x for x in changed))
    return changed


# ----------------------------------------------------------------------------- t368u/t388u: Happy Jump refunds
CLAIM1_ECSTASY_MIGRATION_KEY = "migration_claim_1_ecstasy_v1"


def migrate_claim_1_ecstasy(conn):
    """One-time startup fix (t465u): Claim #1 was an Ecstasy overdose, not Xanax. Records drug 'ecstasy' on the claim, its
    stored breakdown / verification details and linked overdose / forwarded-event rows. If the stored payout is exactly the
    Xanax-OD payout for that policy (same multiplier, payout version, Overdose X, stored loyalty bonus) it becomes the
    Ecstasy-OD payout and usd_value follows the recorded Xanax price; an already corrected, overridden or custom payout is
    kept. Runs once (settings flag, also written when claim #1 does not exist yet)."""
    key = CLAIM1_ECSTASY_MIGRATION_KEY
    if get_setting(conn, key): return None
    now, res = int(time.time()), {"claim_id": 1, "changed": False}
    swap = lambda t: re.sub(r"\bxanax\b", "ecstasy", re.sub(r"\bXanax\b", "Ecstasy", t)) if isinstance(t, str) else t
    def js(t):
        try: v = json.loads(t) if t else None
        except (TypeError, ValueError): v = None
        return v if isinstance(v, dict) else None
    c = conn.execute("SELECT * FROM claims WHERE id = 1").fetchone()
    pol = conn.execute("SELECT * FROM policies WHERE id = ?", (c["policy_id"],)).fetchone() if c is not None else None
    if c is None: res["skipped"] = "no claim #1 at startup"
    elif pol is None or int(_policy_field(pol, "test_mode", 0) or 0) != 0:
        res["skipped"] = "claim #1 has no policy" if pol is None else "test-mode policy"
    elif str(c["drug"] or "").strip().lower() != "xanax": res["skipped"] = "claim #1 drug is %r, not xanax" % (c["drug"],)
    else:
        old = {k: c[k] for k in ("drug", "payout", "usd_value", "base_payout", "loyalty_bonus")}
        bd = js(c["payout_json"])
        new_payout, new_bd, pnote = c["payout"], bd, "kept"
        try:
            odx = bd.get("has_overdose_x") if bd is not None and "has_overdose_x" in bd else None
            tier = bd.get("tier") if bd is not None else None
            x_total, x_bd = calc_payout(conn, pol, "xanax", c["created_at"] or now, odx=odx, tier=tier)
            e_total, e_bd = calc_payout(conn, pol, "ecstasy", c["created_at"] or now, odx=odx, tier=tier)
            sb = None   # loyalty bonus stored on the claim, kept as it was
            if bd is not None and bd.get("override") is None and bd.get("loyalty_bonus") is not None: sb = max(0, int(bd.get("loyalty_bonus") or 0))
            elif bd is None and c["loyalty_bonus"] is not None: sb = max(0, int(c["loyalty_bonus"]))
            if sb is not None:
                x_total, e_total = x_total - int(x_bd["loyalty_bonus"] or 0) + sb, e_total - int(e_bd["loyalty_bonus"] or 0) + sb
            x_total, e_total = int(x_total), int(e_total)
            res.update(expected_xanax_payout=x_total, expected_ecstasy_payout=e_total)
            if bd is not None and bd.get("override") is not None: pnote = "kept (owner payout override)"
            elif c["payout"] is None: pnote = "kept (no stored payout)"
            elif int(c["payout"]) == e_total: pnote = "kept (already the Ecstasy-overdose payout)"
            elif int(c["payout"]) == x_total and x_total != e_total:
                new_payout, pnote = e_total, "updated to the Ecstasy-overdose payout"
                if bd is not None:
                    new_bd = dict(bd)
                    bonus = sb if sb is not None else int(e_bd["loyalty_bonus"] or 0)
                    new_bd.update({k: e_bd[k] for k in ("drug", "per_multiplier", "fulljump_ecstasy", "base_total", "standard_total",
                                                         "odx_total", "loyalty_qualifying_premium", "loyalty_tier") if k in e_bd})
                    new_bd.update(loyalty_bonus=bonus, total=e_total)
                    new_bd["formula"] = ("%s x %s%s%s + %s loyalty = %s" % (
                        e_bd["per_multiplier"], int(e_bd.get("multiplier") or 1), " (Happy Jump Protection Ecstasy)" if e_bd.get("fulljump_ecstasy") else "",
                        " (Overdose X)" if e_bd.get("payout_kind") == "overdose_x" else "", bonus, e_total))
            else: pnote = "kept (custom amount, not the Xanax-overdose payout)"
        except Exception as e:   # never block startup; the drug is still corrected
            pnote = "kept (payout check failed: %s)" % type(e).__name__
        if new_bd is not None and str(new_bd.get("drug") or "").lower() == "xanax": new_bd = dict(new_bd, drug="ecstasy")
        new_usd, new_price = c["usd_value"], c["xanax_price_usd"]
        if new_payout is not None and (c["usd_value"] is not None or c["xanax_price_usd"] is not None):
            price = int(c["xanax_price_usd"]) if c["xanax_price_usd"] is not None else configured_xanax_price(conn)
            new_usd, new_price = int(new_payout) * price, price
        conn.execute("UPDATE claims SET drug = 'ecstasy', payout = ?, payout_json = ?, usd_value = ?, xanax_price_usd = ? WHERE id = 1",
                     (new_payout, json.dumps(new_bd) if new_bd is not None else c["payout_json"], new_usd, new_price))
        vj = js(c["verify_json"])   # verification details; the stored verdict is never changed
        if vj is not None:
            vj = dict(vj, drug="ecstasy")
            b, cur_ = vj.get("baseline"), vj.get("current")
            if isinstance(b, dict) and isinstance(cur_, dict) and b.get("ecstasy") is not None and cur_.get("ecstasy") is not None \
                    and pol["policy_type"] not in PAYOUT_TIERS and conn.execute("SELECT 1 FROM policy_snapshots WHERE policy_id = ?", (pol["id"],)).fetchone():
                try:
                    _, nv = verify_claim_counters(conn, pol, "ecstasy", now, stats=dict(cur_), exclude_claim_id=1)
                    vj.update({k: nv[k] for k in ("reason", "drug_delta", "covered_drugs") if k in nv})
                except Exception: pass
            else: vj["reason"] = swap(vj.get("reason"))
            conn.execute("UPDATE claims SET verify_json = ? WHERE id = 1", (json.dumps(vj),))
        if c["note"] and re.search(r"\bxanax\b", c["note"], re.I):
            conn.execute("UPDATE claims SET note = ? WHERE id = 1", (swap(c["note"]),))
        stamp_claim(conn, 1)
        # linked overdose rows: by claim link, or the same player + overdose counter
        od_rows = conn.execute("""SELECT id, note FROM overdoses WHERE LOWER(COALESCE(drug, '')) IN ('xanax', '') AND (claim_id = 1
                                      OR (? IS NOT NULL AND player_id = ? AND od_count = ?))""", (c["od_count"], c["player_id"], c["od_count"])).fetchall()
        for o in od_rows: conn.execute("UPDATE overdoses SET drug = 'ecstasy', note = ? WHERE id = ?", (swap(o["note"]), o["id"]))
        # linked forwarded events: by claim link, or (no claim link) the same sender + overdose time, naming Claim #1
        fw_rows = conn.execute("""SELECT id FROM forwarded_events WHERE LOWER(COALESCE(drug, '')) IN ('xanax', '') AND (claim_id = 1
                                      OR (claim_id IS NULL AND sender_id = ? AND ? IS NOT NULL AND od_time IS NOT NULL
                                          AND ABS(od_time - ?) <= ? AND COALESCE(reason, '') LIKE 'Claim #1 %'))""",
                               (c["player_id"], c["od_time"], c["od_time"], CLAIM_CLOCK_SLACK)).fetchall()
        for f in fw_rows: conn.execute("UPDATE forwarded_events SET drug = 'ecstasy' WHERE id = ?", (f["id"],))
        a = conn.execute("SELECT * FROM claims WHERE id = 1").fetchone()
        res.update(changed=True, policy_id=pol["id"], policy_type=pol["policy_type"], status=a["status"], old=old,
                   new={k: a[k] for k in ("drug", "payout", "usd_value", "base_payout", "loyalty_bonus")}, payout=pnote,
                   overdoses_updated=[o["id"] for o in od_rows], forwarded_events_updated=[f["id"] for f in fw_rows])
        log.info("Claim #1 corrected to Ecstasy OD: drug %s -> %s, payout %s -> %s (%s), usd_value %s -> %s; overdoses updated %s; forwarded events updated %s",
                 old["drug"], a["drug"], old["payout"], a["payout"], pnote, old["usd_value"], a["usd_value"], res["overdoses_updated"], res["forwarded_events_updated"])
        if a["status"] == "paid" and old["payout"] is not None and a["payout"] != old["payout"]:
            log.warning("Claim #1 was already paid at %s Xanax; it is now recorded as %s Xanax. If the difference was not actually sent or recovered, "
                        "the Xanax ledger / reserve estimate moves by %s Xanax.", old["payout"], a["payout"], int(old["payout"]) - int(a["payout"]))
    res["at"] = now
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, json.dumps(res, sort_keys=True)))
    if not res["changed"]: log.info("Claim #1 Ecstasy fix: nothing changed (%s)", res.get("skipped"))
    return res


# Temporary customer acquisition special (t388u): a paid Happy Jump policy (policy_type 'fulljump') whose coverage has
# ended on or after the cutoff becomes eligible for a Happy Jump refund (default 2 Xanax) ONLY if it has no overdose
# claim, i.e. no claim on the policy in a status other than 'rejected' (denied claims do not block). A claim filed later
# on a policy with an eligible refund auto-voids that refund; if every claim on it is later denied, the refund is
# restored. The owner can switch the special off with the happy_jump_refund_enabled setting. The framework only records
# eligibility and the owner's decisions: nothing is ever sent automatically, and the owner sends the Xanax in Torn and
# then marks the refund paid here.

HJ_REFUND_STATUSES = ("eligible", "paid", "voided")
HJ_REFUND_DEFAULT_XANAX = 2
HJ_REFUND_AUDIT_PREFIX = "HJ refund audit: "


def init_hj_refund_schema(conn):
    """Safe on new and existing databases (CREATE TABLE IF NOT EXISTS; settings inserted only when missing)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS policy_refunds (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_id    INTEGER UNIQUE NOT NULL,
            player_id    TEXT NOT NULL,
            player_name  TEXT,
            policy_type  TEXT NOT NULL,
            amount_xanax INTEGER NOT NULL DEFAULT 2,
            status       TEXT NOT NULL DEFAULT 'eligible',   -- eligible / paid / voided
            reason       TEXT,
            created_at   INTEGER NOT NULL,
            resolved_at  INTEGER,
            resolved_by  TEXT,
            note         TEXT
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_policy_refunds_status ON policy_refunds(status, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_policy_refunds_player ON policy_refunds(player_id)")   # t471u
    conn.execute("""
        CREATE TABLE IF NOT EXISTS policy_refund_audit (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            refund_id  INTEGER,
            policy_id  INTEGER,
            action     TEXT NOT NULL,      -- queued / paid / voided / sweep
            actor      TEXT,
            note       TEXT,
            created_at INTEGER NOT NULL
        )""")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('happy_jump_refund_enabled', 'on')")
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('happy_jump_refund_xanax', ?)",
                 (str(HJ_REFUND_DEFAULT_XANAX),))
    # t436u: track Xanax $ cost on paid refunds for the Owner stats tracker (backdated to the first real policy).
    _add_columns(conn, "policy_refunds", [
        ("xanax_price_usd", "INTEGER"), ("usd_value", "INTEGER"),
        ("price_source", "TEXT"), ("price_recorded_at", "INTEGER"),
    ])
    # Cutoff = first migration time: Happy Jump policies that already expired before it are not queued retroactively;
    # every Happy Jump policy still open at migration is included once it expires.
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('happy_jump_refund_cutoff_ts', ?)",
                 (str(int(time.time())),))
    backfill_hj_refund_prices(conn)


def backfill_paid_claim_prices(conn):
    """t446u: idempotent startup backfill. Paid claims with no recorded Xanax price (or no $ value) get the configured
    price per Xanax ($870,000 until further notice) so the Owner stats $ equivalent includes them. A row that already
    has both xanax_price_usd and usd_value is never touched; a row with a recorded price but no $ value keeps its price."""
    now = int(time.time())
    rows = conn.execute(
        """SELECT id, payout, xanax_price_usd, usd_value FROM claims
           WHERE status = 'paid' AND payout IS NOT NULL AND (xanax_price_usd IS NULL OR usd_value IS NULL)""").fetchall()
    n = 0
    default_price = None
    for r in rows:
        payout = int(r["payout"] or 0)
        if r["xanax_price_usd"] is not None:
            conn.execute("UPDATE claims SET usd_value = ? WHERE id = ? AND usd_value IS NULL",
                         (payout * int(r["xanax_price_usd"]), r["id"]))
            n += 1
            continue
        if default_price is None:
            default_price = configured_xanax_price(conn)
        price = default_price
        usd = payout * price if r["usd_value"] is None else int(r["usd_value"])
        conn.execute(
            """UPDATE claims SET xanax_price_usd = ?, usd_value = ?, price_source = 'backfill', price_recorded_at = ?
               WHERE id = ? AND xanax_price_usd IS NULL""",
            (price, usd, now, r["id"]))
        n += 1
    if n:
        log.info("Backfilled Xanax price on %d paid claim(s)", n)
    return n


def _nearest_xanax_price(conn, ts):
    """Best recorded Xanax market price ($ each) from priced paid claims nearest to timestamp ts."""
    r = conn.execute(
        """SELECT c.xanax_price_usd FROM claims c JOIN policies p ON p.id = c.policy_id
           WHERE p.test_mode = 0 AND c.status = 'paid' AND c.xanax_price_usd IS NOT NULL
           ORDER BY ABS(COALESCE(c.paid_at, c.price_recorded_at, c.created_at) - ?) ASC, c.id DESC LIMIT 1""",
        (int(ts or 0),)).fetchone()
    return int(r["xanax_price_usd"]) if r else None


def backfill_hj_refund_prices(conn):
    """t436u/t437u: idempotent startup backfill for historical paid Happy Jump refunds back to the first real policy.
    Fills missing xanax_price_usd / usd_value (never overwrites a recorded price). t446u: an unpriced refund
    gets the configured price per Xanax ($870,000 until further notice)."""
    now = int(time.time())
    rows = conn.execute(
        """SELECT r.id, r.amount_xanax, r.xanax_price_usd, r.usd_value
           FROM policy_refunds r JOIN policies p ON p.id = r.policy_id
           WHERE p.test_mode = 0 AND p.paid_at IS NOT NULL
             AND r.status = 'paid' AND (r.xanax_price_usd IS NULL OR r.usd_value IS NULL)""").fetchall()
    n = 0
    default_price = None
    for r in rows:
        amt = int(r["amount_xanax"] or 0)
        if r["xanax_price_usd"] is not None:   # price recorded but $ value missing: keep the recorded price
            conn.execute("""UPDATE policy_refunds SET usd_value = ? WHERE id = ? AND usd_value IS NULL""",
                         (amt * int(r["xanax_price_usd"]), r["id"]))
            n += 1
            continue
        # t446u: unpriced paid refunds use the configured price per Xanax ($870,000 until further notice)
        if default_price is None:
            default_price = configured_xanax_price(conn)
        price = default_price
        conn.execute(
            """UPDATE policy_refunds SET xanax_price_usd = ?, usd_value = ?, price_source = 'backfill',
               price_recorded_at = ? WHERE id = ? AND xanax_price_usd IS NULL""",
            (price, amt * price, now, r["id"]))
        n += 1
    if n:
        log.info("Backfilled Xanax price on %d historical paid Happy Jump refund(s)", n)
    return n


def hj_refund_settings(conn):
    enabled = str(get_setting(conn, "happy_jump_refund_enabled", "on") or "on").strip().lower() in ("on", "1", "true", "yes")
    amount = to_int(get_setting(conn, "happy_jump_refund_xanax", str(HJ_REFUND_DEFAULT_XANAX)))
    if amount is None or amount <= 0:
        amount = HJ_REFUND_DEFAULT_XANAX
    cutoff = to_int(get_setting(conn, "happy_jump_refund_cutoff_ts", None))
    return {"enabled": enabled, "amount_xanax": amount, "cutoff_ts": cutoff}


def _hj_refund_audit(conn, refund_id, policy_id, action, actor, note, now):
    conn.execute("""INSERT INTO policy_refund_audit (refund_id, policy_id, action, actor, note, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)""", (refund_id, policy_id, action, actor, note, now))
    log.info("%s%s refund #%s policy #%s by %s%s", HJ_REFUND_AUDIT_PREFIX, action, refund_id, policy_id, actor,
             (": " + note) if note else "")


def _hj_claim_info(conn, policy_id):
    rows = conn.execute("SELECT id, status FROM claims WHERE policy_id = ? ORDER BY id", (policy_id,)).fetchall()
    live = [r for r in rows if r["status"] != "rejected"]
    pick = (live or rows)
    status = pick[-1]["status"] if pick else None
    return {"has_claim": bool(rows),
            "has_active_claim": bool(live),
            "claim_status": status,
            "claim_status_label": CLAIM_STATUS_LABELS.get(status, status) if status else None,
            "claim_statuses": [r["status"] for r in rows],
            "claim_ids": [r["id"] for r in rows]}


def hj_refund_row(conn, r):
    d = dict(r)
    d.update(_hj_claim_info(conn, r["policy_id"]))
    p = conn.execute("SELECT status, end_time, paid_at FROM policies WHERE id = ?", (r["policy_id"],)).fetchone()
    d["policy_status"] = p["status"] if p else None
    d["policy_end_time"] = p["end_time"] if p else None
    d["profile_url"] = _profile(r["player_id"])
    d.update(hj_customer_type_fields(conn, r["policy_id"]))   # t478u
    return d


# t478u: the free Happy Jump (no-OD) refund is for FIRST-TIME customers only. A customer is a first-time customer for a
# Happy Jump policy P when they have no earlier genuine paid policy of ANY type. "Earlier" is ordered by
# (paid_at, id) strictly before (P.paid_at, P.id). A genuine paid policy is one that was paid and activated:
# paid_at set, not an owner test purchase, premium not refunded, and status active / expired / replaced (replaced =
# bought again, premium kept). Unpaid or abandoned registrations (pending / unpaid, paid_at NULL), owner test
# purchases, and paid-but-rejected policies (never activated; premium owed back or refunded) do NOT make a customer
# a repeat customer. Later purchases never disqualify the customer's first policy.
HJ_FIRST_TIME_CATEGORY = "free_happy_jump_first_time"
HJ_REPEAT_SKIP_NOTE = "Not queued: repeat customer; only first-time customers qualify for the free Happy Jump refund"
HJ_REPEAT_LIMIT_NOTE = "Repeat customer: only first-time customers qualify for the free Happy Jump refund"
HJ_GENUINE_PAID_STATUSES = ("active", "expired", "replaced", "claimed")


def prior_paid_policies_for_customer(conn, policy_id):
    """t478u: genuine paid policies of any type bought by the same customer strictly before policy_id, oldest first."""
    p = conn.execute("SELECT id, player_id, paid_at FROM policies WHERE id = ?", (policy_id,)).fetchone()
    if p is None:
        return []
    anchor = p["paid_at"] if p["paid_at"] is not None else 0
    marks = ",".join("?" * len(HJ_GENUINE_PAID_STATUSES))
    return conn.execute(f"""SELECT q.id, q.policy_type, q.paid_at, q.status FROM policies q
                             WHERE CAST(q.player_id AS TEXT) = CAST(? AS TEXT) AND q.id != ?
                               AND q.paid_at IS NOT NULL AND COALESCE(q.test_mode, 0) = 0
                               AND q.refund_status IS NULL AND q.status IN ({marks})
                               AND (q.paid_at < ? OR (q.paid_at = ? AND q.id < ?))
                             ORDER BY q.paid_at, q.id""",
                        (str(p["player_id"]), p["id"], *HJ_GENUINE_PAID_STATUSES, anchor, anchor, p["id"])).fetchall()


def is_first_time_customer_for_policy(conn, player_id, policy_id):
    """t478u: True when the customer had no genuine paid policy before policy_id."""
    return not prior_paid_policies_for_customer(conn, policy_id)


def hj_customer_type_fields(conn, policy_id):
    prior = prior_paid_policies_for_customer(conn, policy_id)
    first = not prior
    return {"first_time_customer": first,
            "customer_type": "first_time" if first else "repeat",
            "customer_type_label": "First-time" if first else "Repeat customer",
            "refund_category": HJ_FIRST_TIME_CATEGORY if first else "happy_jump_repeat_customer",
            "prior_policy_count": len(prior),
            "prior_policy_id": prior[0]["id"] if prior else None,
            "prior_policy_type": prior[0]["policy_type"] if prior else None,
            "prior_policy_name": policy_display_name(prior[0]["policy_type"]) if prior else None}


def _hj_prior_text(fields):
    return f"earlier policy #{fields['prior_policy_id']}, {fields['prior_policy_name']}"


def hj_refund_customer_tracking(conn):
    """t478u: Owner Dashboard tracking that separates first-time free Happy Jump refunds from repeat-customer
    Happy Jump policies. Read-only."""
    ft = {"eligible": 0, "eligible_xanax": 0, "paid": 0, "paid_xanax": 0, "voided": 0, "voided_xanax": 0}
    legacy = {"total": 0, "eligible": 0, "paid": 0, "voided": 0}
    for r in conn.execute("SELECT id, policy_id, status, amount_xanax FROM policy_refunds WHERE policy_type = 'fulljump'"):
        amt = int(r["amount_xanax"] or 0)
        if is_first_time_customer_for_policy(conn, None, r["policy_id"]):
            if r["status"] in HJ_REFUND_STATUSES:
                ft[r["status"]] = ft.get(r["status"], 0) + 1
                ft[r["status"] + "_xanax"] = ft.get(r["status"] + "_xanax", 0) + amt
        else:
            legacy["total"] += 1
            if r["status"] in legacy:
                legacy[r["status"]] += 1
    marks = ",".join("?" * len(HJ_GENUINE_PAID_STATUSES))
    repeat_policies = 0
    repeat_customers = set()
    for p in conn.execute(f"""SELECT id, player_id FROM policies p
                               WHERE p.policy_type = 'fulljump' AND p.paid_at IS NOT NULL
                                 AND COALESCE(p.test_mode, 0) = 0 AND p.refund_status IS NULL
                                 AND p.status IN ({marks})""", HJ_GENUINE_PAID_STATUSES):
        if not is_first_time_customer_for_policy(conn, p["player_id"], p["id"]):
            repeat_policies += 1
            repeat_customers.add(str(p["player_id"]))
    return {"first_time_refunds": ft,
            "repeat_customers": {"happy_jump_policies": repeat_policies,
                                 "customers": len(repeat_customers),
                                 "legacy_refund_rows": legacy}}


def list_hj_refunds(conn, status="eligible"):
    with conn:
        _hj_sync_claim_voids(conn, int(time.time()))   # t388u
    status = (status or "eligible").strip().lower()
    if status not in HJ_REFUND_STATUSES + ("all",):
        raise ValueError("status must be eligible, paid, voided or all")
    if status == "all":
        rows = conn.execute("SELECT * FROM policy_refunds ORDER BY id DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM policy_refunds WHERE status = ? ORDER BY id DESC", (status,)).fetchall()
    counts = {s: 0 for s in HJ_REFUND_STATUSES}
    for r in conn.execute("SELECT status, COUNT(*) AS n FROM policy_refunds GROUP BY status"):
        counts[r["status"]] = r["n"]
    owed = conn.execute("SELECT COALESCE(SUM(amount_xanax), 0) FROM policy_refunds WHERE status = 'eligible'").fetchone()[0]
    cfg = hj_refund_settings(conn)
    out_rows = []
    for r in rows:
        d = hj_refund_row(conn, r)
        d["limit_note"] = None
        if r["status"] == "eligible" and not d["first_time_customer"]:   # t478u
            d["limit_note"] = (f"{HJ_REPEAT_LIMIT_NOTE} ({_hj_prior_text(d)}). Void this refund instead.")
        elif r["status"] == "eligible":   # t471u
            paid = conn.execute("""SELECT id, policy_id FROM policy_refunds WHERE CAST(player_id AS TEXT) = CAST(? AS TEXT)
                                    AND policy_type = 'fulljump' AND status = 'paid' AND id != ? ORDER BY id LIMIT 1""",
                                (str(r["player_id"]), r["id"])).fetchone()
            if paid is not None:
                d["limit_note"] = (f"Customer already received Happy Jump refund #{paid['id']} (policy #{paid['policy_id']}). "
                                   "Each customer can get this refund only once.")
            else:
                other = conn.execute("""SELECT id, policy_id FROM policy_refunds
                                      WHERE CAST(player_id AS TEXT) = CAST(? AS TEXT) AND policy_type = 'fulljump' AND status = 'eligible' AND id != ?
                                      ORDER BY id LIMIT 1""", (str(r["player_id"]), r["id"])).fetchone()
                if other is not None:
                    d["limit_note"] = (f"Customer also has eligible Happy Jump refund #{other['id']} (policy #{other['policy_id']}). "
                                       "Each customer can get this refund only once; marking one paid voids the other.")
        out_rows.append(d)
    return {"status": status, "refunds": out_rows,
            "counts": counts, "eligible_xanax_owed": int(owed or 0),
            "settings": cfg, "duplicate_customers": _hj_duplicate_customers(conn),
            "customer_tracking": hj_refund_customer_tracking(conn)}


def _hj_has_blocking_claim(conn, policy_id):
    """t388u: True when the policy has any claim that is not denied (pending / needs_review / paid ...)."""
    return conn.execute("SELECT 1 FROM claims WHERE policy_id = ? AND status != 'rejected' LIMIT 1",
                        (policy_id,)).fetchone() is not None


# t471u: each customer (player_id) can qualify for and receive only ONE Happy Jump refund under the special.
# A refund counts as the customer's one refund while it is 'eligible' (queued, waiting for the owner to send it) or
# 'paid'. A 'voided' refund (auto-voided because a claim was filed, or voided by the owner) does not count, so a
# customer whose only earlier refund was voided can qualify again on a later Happy Jump policy.
HJ_REFUND_COUNTED_STATUSES = ("eligible", "paid")
HJ_LIMIT_VOID_NOTE = "Auto-voided: customer already received a Happy Jump refund (one per customer)"
HJ_LIMIT_SKIP_NOTE = "Not queued: customer already has a Happy Jump refund (one per customer)"


def customer_happy_jump_refund(conn, player_id, exclude_refund_id=None):
    """t471u: the customer's one counted Happy Jump refund (paid first, then the oldest eligible), or None.
    policy_refunds.player_id is TEXT while policies.player_id is INTEGER, so both are compared as text."""
    sql = """SELECT id, policy_id, status, player_id FROM policy_refunds
              WHERE CAST(player_id AS TEXT) = CAST(? AS TEXT) AND policy_type = 'fulljump' AND status IN ('eligible', 'paid')"""
    args = [str(player_id)]
    if exclude_refund_id is not None:
        sql += " AND id != ?"
        args.append(exclude_refund_id)
    sql += " ORDER BY CASE status WHEN 'paid' THEN 0 ELSE 1 END, id LIMIT 1"
    return conn.execute(sql, args).fetchone()


def _hj_limit_void_other_eligible(conn, paid_row, now, by):
    """t471u: once a customer has a paid Happy Jump refund, any other still-eligible refund for the same customer
    (only possible from rows queued before the one-per-customer limit) is auto-voided so it cannot be paid too."""
    others = conn.execute("""SELECT id, policy_id FROM policy_refunds WHERE CAST(player_id AS TEXT) = CAST(? AS TEXT)
                              AND policy_type = 'fulljump' AND status = 'eligible' AND id != ? ORDER BY id""",
                          (str(paid_row["player_id"]), paid_row["id"])).fetchall()
    for o in others:
        note = HJ_LIMIT_VOID_NOTE + f" (refund #{paid_row['id']})"
        cur = conn.execute("""UPDATE policy_refunds SET status = 'voided', resolved_at = ?, resolved_by = 'system', note = ?
                               WHERE id = ? AND status = 'eligible'""", (now, note, o["id"]))
        if cur.rowcount == 1:
            _hj_refund_audit(conn, o["id"], o["policy_id"], "voided", by, note, now)
    return len(others)


def _hj_duplicate_customers(conn):
    """t471u: customers holding more than one counted (eligible/paid) Happy Jump refund, e.g. queued before the
    one-per-customer limit. Read-only; nothing is changed automatically."""
    rows = conn.execute("""SELECT CAST(player_id AS TEXT) AS player_id, COUNT(*) AS n, GROUP_CONCAT(id) AS refund_ids
                             FROM policy_refunds WHERE policy_type = 'fulljump' AND status IN ('eligible', 'paid')
                            GROUP BY CAST(player_id AS TEXT) HAVING COUNT(*) > 1 ORDER BY MIN(id)""").fetchall()
    return [{"player_id": r["player_id"], "counted_refunds": r["n"],
             "refund_ids": [int(x) for x in str(r["refund_ids"]).split(",")]} for r in rows]


HJ_AUTO_VOID_NOTE = "Auto-voided: claim filed on policy"
HJ_RESTORE_NOTE = "Restored: every claim on the policy was denied"


def _hj_sync_claim_voids(conn, now):
    """t388u: auto-void eligible refunds whose policy got a (non-denied) claim; restore refunds that the system
    auto-voided once every claim on the policy is denied. Owner decisions (paid / owner-voided) are never changed."""
    changed = 0
    for r in conn.execute("SELECT * FROM policy_refunds WHERE status = 'eligible'").fetchall():
        if _hj_has_blocking_claim(conn, r["policy_id"]):
            conn.execute("""UPDATE policy_refunds SET status = 'voided', resolved_at = ?, resolved_by = 'system', note = ?
                             WHERE id = ? AND status = 'eligible'""", (now, HJ_AUTO_VOID_NOTE, r["id"]))
            _hj_refund_audit(conn, r["id"], r["policy_id"], "voided", "system", HJ_AUTO_VOID_NOTE, now)
            changed += 1
    for r in conn.execute("""SELECT * FROM policy_refunds WHERE status = 'voided' AND resolved_by = 'system'
                             AND note = ?""", (HJ_AUTO_VOID_NOTE,)).fetchall():
        # t471u: never restore a refund if the customer already has another eligible/paid Happy Jump refund.
        # t478u: never restore a refund on a repeat customer's policy (first-time customers only).
        if not _hj_has_blocking_claim(conn, r["policy_id"]) and \
                customer_happy_jump_refund(conn, r["player_id"], exclude_refund_id=r["id"]) is None and \
                is_first_time_customer_for_policy(conn, r["player_id"], r["policy_id"]):
            conn.execute("""UPDATE policy_refunds SET status = 'eligible', resolved_at = NULL, resolved_by = NULL, note = ?
                             WHERE id = ? AND status = 'voided'""", (HJ_RESTORE_NOTE, r["id"]))
            _hj_refund_audit(conn, r["id"], r["policy_id"], "restored", "system", HJ_RESTORE_NOTE, now)
            changed += 1
    return changed


def sweep_happy_jump_refunds(now=None, actor="sweep"):
    """t388u: queue one 'eligible' refund for every paid Happy Jump policy with no overdose claim whose coverage ended
    on/after the cutoff and that has no refund row yet. Also auto-voids eligible refunds that got a claim later.
    Idempotent. Returns the number newly queued.
    t471u: at most one counted (eligible/paid) Happy Jump refund per customer; the write lock (BEGIN IMMEDIATE) makes
    the check and the insert atomic against concurrent sweeps.
    t478u: only first-time customers qualify; a Happy Jump policy bought by a repeat customer is skipped and the skip
    is recorded once in policy_refund_audit (action 'skipped_repeat')."""
    now = int(now if now is not None else time.time())
    conn = db()
    queued = []
    skipped = 0
    try:
        with conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            cfg = hj_refund_settings(conn)
            _hj_sync_claim_voids(conn, now)   # t388u: runs even when the special is switched off
            if not cfg["enabled"] or cfg["cutoff_ts"] is None:
                return 0
            rows = conn.execute("""
                SELECT p.* FROM policies p
                 WHERE p.policy_type = 'fulljump' AND p.paid_at IS NOT NULL
                   AND p.status IN ('active', 'expired') AND COALESCE(p.replaced, 0) = 0
                   AND COALESCE(p.test_mode, 0) = 0 AND p.refund_status IS NULL
                   AND COALESCE(p.owner_manual, 0) = 0   -- OIB-154: manual entries do not get the free refund
                   AND p.end_time IS NOT NULL AND p.end_time > 0 AND p.end_time <= ? AND p.end_time >= ?
                   AND NOT EXISTS (SELECT 1 FROM policy_refunds r WHERE r.policy_id = p.id)
                   AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.policy_id = p.id AND c.status != 'rejected')
                 ORDER BY p.id""", (now, cfg["cutoff_ts"])).fetchall()
            for p in rows:
                earlier = prior_paid_policies_for_customer(conn, p["id"])   # t478u: first-time customers only
                if earlier:
                    skipped += 1
                    if conn.execute("""SELECT 1 FROM policy_refund_audit WHERE policy_id = ? AND action = 'skipped_repeat'
                                       LIMIT 1""", (p["id"],)).fetchone() is None:
                        _hj_refund_audit(conn, None, p["id"], "skipped_repeat", actor,
                                         HJ_REPEAT_SKIP_NOTE + f" (earlier policy #{earlier[0]['id']}, "
                                         f"{policy_display_name(earlier[0]['policy_type'])})", now)
                    continue
                prior = customer_happy_jump_refund(conn, p["player_id"])   # t471u
                if prior is not None:
                    skipped += 1
                    if conn.execute("""SELECT 1 FROM policy_refund_audit WHERE policy_id = ? AND action = 'skipped_limit'
                                       LIMIT 1""", (p["id"],)).fetchone() is None:
                        _hj_refund_audit(conn, None, p["id"], "skipped_limit", actor,
                                       HJ_LIMIT_SKIP_NOTE + f" (refund #{prior['id']}, policy #{prior['policy_id']}, "
                                       f"{prior['status']})", now)
                    continue
                info = _hj_claim_info(conn, p["id"])
                ended_how = "Happy Jump coverage ended manually" if _policy_field(p, "end_reason") == "manual_end" else "Happy Jump coverage ended"
                reason = ended_how + (
                    " (only denied claim on policy)" if info["has_claim"] else " (no overdose claim)")
                cur = conn.execute("""INSERT OR IGNORE INTO policy_refunds
                        (policy_id, player_id, player_name, policy_type, amount_xanax, status, reason, created_at)
                        VALUES (?, ?, ?, ?, ?, 'eligible', ?, ?)""",
                                   (p["id"], str(p["player_id"]), p["player_name"], p["policy_type"],
                                    cfg["amount_xanax"], reason, now))
                if cur.rowcount != 1:
                    continue
                rid = cur.lastrowid
                queued.append(rid)
                _hj_refund_audit(conn, rid, p["id"], "queued", actor, reason, now)
                notify_hj_refund(conn, rid)
    finally:
        conn.close()
    if queued or skipped:
        log.info("Happy Jump refunds: %d newly queued, %d skipped (one refund per customer)", len(queued), skipped)
    return len(queued)


def sweep_hj_refunds_safely(now=None):
    try:
        return sweep_happy_jump_refunds(now)
    except Exception:
        log.exception("Happy Jump refund sweep failed")
        return 0


def notify_hj_refund(conn, refund_id):
    """Discord alert (respects the master switch) that a Happy Jump refund is ready for the owner to send in Torn."""
    try:
        r = conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (refund_id,)).fetchone()
        if r is None:
            return
        info = _hj_claim_info(conn, r["policy_id"])
        who = f"{_notify_clean(r['player_name'] or '?', 60)} [{r['player_id']}]"
        claim = "no overdose claim" + (" (earlier claim denied)" if info["has_claim"] else "")
        content = (f"Happy Jump refund ready (no-OD special): refund #{r['id']}, policy #{r['policy_id']}, {who}, "
                   f"{r['amount_xanax']} Xanax ({claim}). Send it in Torn yourself, then mark it paid: "
                   "Owner Dashboard > Happy Jump Refunds, or venv/bin/python app.py refund-pay " + str(r["id"]))
        _notify_queue(conn, "refund", ("hj", r["id"]), content)
    except Exception as e:
        log.warning("Discord Happy Jump refund notification skipped: %s", type(e).__name__)


def resolve_hj_refund(refund_id, action, note=None, by="owner", now=None):
    """action 'pay' -> paid, 'void' -> voided. Only an 'eligible' refund can be resolved (never paid twice).
    t388u: a refund is first synced with claims, so paying is refused (and the refund auto-voided) if a non-denied
    claim was filed on the policy after it was queued.
    t471u: paying is refused if the customer already has another PAID Happy Jump refund (one per customer); after a
    refund is paid, any other still-eligible refund for the same customer is auto-voided.
    t478u: paying is refused if the refund's policy was bought by a repeat customer (first-time customers only).
    Returns (ok, message, row or None)."""
    now = int(now if now is not None else time.time())
    new_status = {"pay": "paid", "void": "voided"}[action]
    note = (str(note).strip()[:500] or None) if note is not None else None
    # t436u/t442u: price per Xanax from the configured price, read before taking the DB write lock.
    price, price_source = claim_xanax_price(None) if action == "pay" else (None, None)
    conn = db()
    try:
        with conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")   # t471u
            _hj_sync_claim_voids(conn, now)
            r = conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (refund_id,)).fetchone()
            if r is None:
                return False, f"Happy Jump refund #{refund_id} not found.", None
            if r["status"] == "voided" and r["resolved_by"] == "system" and action == "pay":
                return False, (f"Happy Jump refund #{refund_id} was auto-voided because a claim was filed on policy "
                               f"#{r['policy_id']}; only Happy Jump policies with no overdose claim get this refund."), hj_refund_row(conn, r)
            if r["status"] != "eligible":
                return False, (f"Happy Jump refund #{refund_id} is already {r['status']}; only an eligible refund "
                               "can be marked paid or voided."), hj_refund_row(conn, r)
            if action == "pay":
                prior = conn.execute("""SELECT id, policy_id FROM policy_refunds
                                         WHERE CAST(player_id AS TEXT) = CAST(? AS TEXT) AND policy_type = 'fulljump' AND status = 'paid' AND id != ?
                                         ORDER BY id LIMIT 1""", (str(r["player_id"]), refund_id)).fetchone()
                if prior is not None:
                    return False, (f"Happy Jump refund #{refund_id} cannot be marked paid: "
                                   f"{r['player_name'] or 'customer'} [{r['player_id']}] already received Happy Jump "
                                   f"refund #{prior['id']} (policy #{prior['policy_id']}). Each customer can get this "
                                   "refund only once. Void this refund instead."), hj_refund_row(conn, r)
                fields = hj_customer_type_fields(conn, r["policy_id"])   # t478u
                if not fields["first_time_customer"]:
                    return False, (f"Happy Jump refund #{refund_id} cannot be marked paid: "
                                   f"{r['player_name'] or 'customer'} [{r['player_id']}] is a repeat customer "
                                   f"({_hj_prior_text(fields)}). Only first-time customers qualify for the free Happy "
                                   "Jump refund. Void this refund instead."), hj_refund_row(conn, r)
                amt = int(r["amount_xanax"] or 0)
                usd = amt * price if price is not None else None
                cur = conn.execute(
                    """UPDATE policy_refunds SET status = ?, resolved_at = ?, resolved_by = ?,
                              note = COALESCE(?, note), xanax_price_usd = ?, usd_value = ?,
                              price_source = ?, price_recorded_at = ?
                       WHERE id = ? AND status = 'eligible'""",
                    (new_status, now, "owner", note, price, usd,
                     price_source if usd is not None else None, now if usd is not None else None, refund_id))
            else:
                cur = conn.execute("""UPDATE policy_refunds SET status = ?, resolved_at = ?, resolved_by = ?,
                                             note = COALESCE(?, note) WHERE id = ? AND status = 'eligible'""",
                                   (new_status, now, "owner", note, refund_id))
            if cur.rowcount != 1:
                return False, f"Happy Jump refund #{refund_id} was changed by another request.", None
            _hj_refund_audit(conn, refund_id, r["policy_id"], new_status, by, note, now)
            if action == "pay":
                _hj_limit_void_other_eligible(conn, r, now, by)   # t471u
            r = conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (refund_id,)).fetchone()
            return True, f"Happy Jump refund #{refund_id} marked {new_status}.", hj_refund_row(conn, r)
    finally:
        conn.close()


@app.route("/api/admin/refunds", methods=["GET"])
def admin_hj_refunds():
    problem = _visitor_bearer_only()
    if problem:
        return problem
    conn = db()
    try:
        try:
            return jsonify(list_hj_refunds(conn, request.args.get("status", "eligible")))
        except ValueError as e:
            return err(str(e))
    finally:
        conn.close()


def _hj_refund_note():
    data = json_body() or {}
    return data.get("note")


@app.post("/api/admin/refunds/<int:refund_id>/pay")
def admin_hj_refund_pay(refund_id):
    problem = _visitor_bearer_only()
    if problem:
        return problem
    ok, msg, row = resolve_hj_refund(refund_id, "pay", _hj_refund_note(), by="owner")
    if not ok:
        return jsonify({"error": msg, "refund": row}), (404 if row is None and "not found" in msg else 409)
    return jsonify({"success": True, "message": msg, "refund": row})


@app.post("/api/admin/refunds/<int:refund_id>/void")
def admin_hj_refund_void(refund_id):
    problem = _visitor_bearer_only()
    if problem:
        return problem
    ok, msg, row = resolve_hj_refund(refund_id, "void", _hj_refund_note(), by="owner")
    if not ok:
        return jsonify({"error": msg, "refund": row}), (404 if row is None and "not found" in msg else 409)
    return jsonify({"success": True, "message": msg, "refund": row})


@app.post("/api/admin/refunds/sweep")
def admin_hj_refund_sweep():
    problem = _visitor_bearer_only()
    if problem:
        return problem
    n = sweep_happy_jump_refunds(actor="owner")
    conn = db()
    try:
        data = list_hj_refunds(conn, "eligible")
    finally:
        conn.close()
    data.update({"success": True, "queued": n, "message": f"{n} Happy Jump refund(s) newly queued."})
    return jsonify(data)


def cli_hj_refunds(cmd, args):
    """refunds <eligible|paid|voided|all> | refund-pay <id> [note] | refund-void <id> [note] | refund-sweep"""
    if cmd == "refund-sweep":
        n = sweep_happy_jump_refunds(actor="cli")
        print(f"{n} Happy Jump refund(s) newly queued.")
        cmd, args = "refunds", ["eligible"]
    if cmd in ("refund-pay", "refund-void"):
        rid = to_int(args[0]) if args else None
        if rid is None:
            print(f"Usage: python app.py {cmd} <refund_id> [note]")
            return 2
        ok, msg, _ = resolve_hj_refund(rid, "pay" if cmd == "refund-pay" else "void", " ".join(args[1:]) or None, by="cli")
        print(msg)
        return 0 if ok else 1
    status = (args[0] if args else "eligible").lower()
    conn = db()
    try:
        try:
            data = list_hj_refunds(conn, status)
        except ValueError as e:
            print(str(e))
            return 2
        cfg = data["settings"]
        c = data["counts"]
        print(f"Happy Jump refunds ({data['status']}): eligible {c['eligible']}, paid {c['paid']}, voided {c['voided']}; "
              f"{data['eligible_xanax_owed']} Xanax owed on eligible refunds. Framework "
              f"{'ON' if cfg['enabled'] else 'OFF'}, {cfg['amount_xanax']} Xanax each, cutoff {_ts(cfg['cutoff_ts'])}.")
        if not data["refunds"]:
            print("  (none)")
        for r in data["refunds"]:
            claim = ("claim: " + ", ".join(r["claim_statuses"])) if r["has_claim"] else "no claim"
            line = (f"refund #{r['id']:<5} {r['status']:8} policy #{r['policy_id']:<5} {r['player_name'] or '?'} "
                    f"[{r['player_id']}] {r['amount_xanax']} Xanax  eligible {_ts(r['created_at'])}  {claim}")
            if r["resolved_at"]:
                line += f"  {r['status']} {_ts(r['resolved_at'])} by {r['resolved_by']}"
            if r["note"]:
                line += f"  note: {r['note']}"
            print(line)
    finally:
        conn.close()
    return 0

OWNER_COMMANDS = {"summary", "stats", "price", "claims", "unmatched", "forwards", "refunds", "overdoses", "pay", "reject", "deny", "approve",
                  "refund-unmatched", "ignore-unmatched", "credit-unmatched", "refunded", "reports", "report"}

def database_location_text():
    """t327u: where the database lives and why (for the deploy logs). Paths only, never secrets."""
    if os.environ.get("DB_PATH"):
        how = "set by DB_PATH"
    elif os.environ.get("DATA_DIR"):
        how = "DATA_DIR is used"
    elif os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"):
        how = "DATA_DIR not set; using RAILWAY_VOLUME_MOUNT_PATH"
    else:
        how = "DATA_DIR not set; using the app folder"
    return f"Database: {os.path.abspath(DB_PATH)} ({how})"


init_db()
log.info(database_location_text())
if (os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PROJECT_ID")) and not (
        os.environ.get("DATA_DIR") or os.environ.get("DB_PATH") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")):
    log.warning("Running on Railway without DATA_DIR: the database is NOT on a volume and is lost on every redeploy.")
log_discord_status()   # t290u: "Discord notifications: on/off", never the URL
log.info("Owner key check: %s", owner_key_diagnostic()["text"])   # t319u: source, length, format only; never the key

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
    if len(sys.argv) >= 2 and sys.argv[1] in ("notify-test", "notify-status"):
        sys.exit(cli_notify(sys.argv[1]))
    if len(sys.argv) >= 2 and sys.argv[1] == "notify":   # t295u
        if len(sys.argv) != 3 or sys.argv[2] not in ("on", "off", "status"):
            sys.exit("Usage: python app.py notify on|off|status")
        sys.exit(cli_notify("notify-status" if sys.argv[2] == "status" else sys.argv[2]))
    if len(sys.argv) >= 2 and sys.argv[1] in ("poll", "odcheck"):
        if not load_owner_key():
            sys.exit("No owner key configured (TORN_OWNER_KEY or owner_key.txt).")
        if sys.argv[1] == "poll":
            print("Activated policies:", poll_once(overdoses=False) or "none")
        res = poll_overdoses()
        print("Overdoses detected:", ", ".join(f"player {r[0]} #{r[1]} -> {r[2]}" for r in res) or "none")
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "backup":
        sys.exit(cli_backup(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "dupes":
        sys.exit(cli_dupes())
    if len(sys.argv) >= 2 and sys.argv[1] == "setting":   # t337u
        sys.exit(cli_setting(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "reserve":
        sys.exit(cli_reserve(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] in ("daily-status", "daily-summary"):
        sys.exit(cli_daily(sys.argv[1], sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "visitors":   # t341u
        sys.exit(cli_visitors(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "faction-report":   # t340u
        sys.exit(cli_faction_report(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] in ("testimonials", "testimonial"):   # t340u
        sys.exit(cli_testimonials(sys.argv[1], sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] in ("referral-payouts", "referral-report"):
        sys.exit(cli_referral(sys.argv[1:]))
    if len(sys.argv) >= 2 and sys.argv[1] in ("refund-pay", "refund-void", "refund-sweep"):   # t368u
        sys.exit(cli_hj_refunds(sys.argv[1], sys.argv[2:]))
    if len(sys.argv) >= 3 and sys.argv[1] == "refunds" and sys.argv[2] in ("eligible", "paid", "voided", "all", "hj"):   # t368u
        sys.exit(cli_hj_refunds("refunds", ["eligible"] if sys.argv[2] == "hj" else sys.argv[2:3]))
    if len(sys.argv) >= 2 and sys.argv[1] in OWNER_COMMANDS:
        sys.exit(cli_owner(sys.argv[1:]))
    if len(sys.argv) >= 2:
        sys.exit(CLI_USAGE)
    start_background()
    port = int(os.environ.get("PORT", "5000"))
    print(f"OD Insurance running at http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
@app.route("/api/admin/monitored", methods=["GET", "POST"])
def admin_monitored():
    """Owner only. GET lists monitored customers with claim-history summaries. POST flags a customer or updates
    the note / name of one already flagged: {player_id, note?, player_name?}."""
    problem = require_owner()
    if problem:
        return problem
    conn = db()
    try:
        if request.method == "GET":
            return jsonify({"customers": list_monitored_customers(conn)})
        data = json_body() or {}
        pid = _monitored_player_id(data.get("player_id"))
        if pid is None:
            return err("Enter a valid Torn player ID (numbers only).")
        note = data.get("note")
        note = str(note).strip()[:MONITORED_NOTE_MAX] if note is not None else None
        name = data.get("player_name")
        name = str(name).strip()[:60] if name is not None else None
        now = int(time.time())
        with conn:
            existing = conn.execute("SELECT * FROM monitored_customers WHERE player_id = ?", (pid,)).fetchone()
            if existing is None:
                if not name:
                    name = _monitored_summary(conn, int(pid))["latest_name"]
                conn.execute("""INSERT INTO monitored_customers (player_id, player_name, note, flagged_at, updated_at)
                                VALUES (?, ?, ?, ?, ?)""", (pid, name or None, note or "Monitor claim history", now, now))
                msg = f"Player [{pid}] flagged for claim-history monitoring."
            else:
                conn.execute("UPDATE monitored_customers SET note = COALESCE(?, note), player_name = COALESCE(?, player_name), "
                             "updated_at = ? WHERE player_id = ?", (note if note else None, name or None, now, pid))
                msg = f"Monitoring note for player [{pid}] updated."
        row = [c for c in list_monitored_customers(conn) if c["player_id"] == pid]
        return jsonify({"success": True, "message": msg, "customer": row[0] if row else None,
                        "customers": list_monitored_customers(conn)})
    finally:
        conn.close()


@app.route("/api/admin/monitored/<player_id>", methods=["DELETE", "POST"])
def admin_monitored_remove(player_id):
    """Owner only. Unflag a customer (DELETE, or POST with {action: 'remove'})."""
    problem = require_owner()
    if problem:
        return problem
    if request.method == "POST" and str((json_body() or {}).get("action") or "remove") != "remove":
        return err("Unknown action.")
    pid = _monitored_player_id(player_id)
    if pid is None:
        return err("Enter a valid Torn player ID (numbers only).")
    conn = db()
    try:
        with conn:
            cur = conn.execute("DELETE FROM monitored_customers WHERE player_id = ?", (pid,))
        if not cur.rowcount:
            return err(f"Player [{pid}] is not flagged for monitoring.", 404)
        return jsonify({"success": True, "message": f"Player [{pid}] removed from monitored customers.",
                        "customers": list_monitored_customers(conn)})
    finally:
        conn.close()
