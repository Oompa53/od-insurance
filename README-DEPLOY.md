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
| `PUBLIC_API_BASE` (optional) | e.g. `https://www.tornodinsurance.com` | Only if the page is hosted somewhere other than the API. Not needed on Railway: the page calls its own address. |
| Replicas | 1 | Never scale out: one database file, one poller. |
| Healthcheck path | `/healthz` | Returns only `{"ok": true, "status": "ok"}` (503 if the database can't be read). Poller and owner-key status are on the owner dashboard. |
| `TRUSTED_PROXIES` (optional) | `1` (default) | How many proxy hops to trust for the visitor's IP (`X-Forwarded-For`) and HTTPS (`X-Forwarded-Proto`). Railway's edge is one hop. Set `0` if the server is reachable directly with no proxy, `2` only if you add another proxy (e.g. Cloudflare) in front of Railway. |
| `BACKUP_KEEP` (optional) | `14` (default) | How many database backups `python app.py backup` keeps in the backup folder. |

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
railway domain                     # generates https://<name>.up.railway.app; this service is od-insurance-production.up.railway.app, live site https://www.tornodinsurance.com
```

Then set Healthcheck Path `/healthz` in the dashboard (Settings → Deploy) and run `railway up` again.

## Verify

1. `https://<your-domain>/healthz` shows `{"ok": true, "status": "ok"}`. (Poller and owner-key status: owner dashboard,
   or the startup logs, which name the database path and whether `DATA_DIR` was used.)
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
python app.py backup          # database copy now -> /data/backups (keeps the newest BACKUP_KEEP, default 14)
python app.py dupes           # read-only list of suspected duplicate claims (same overdose claimed twice)
python app.py daily-status    # automatic backup, daily summary and reserve status
python app.py reserve         # reserve vs threshold and where the number comes from; 'reserve check' reads Torn now
python app.py setting         # list the daily-job settings; e.g. 'setting reserve_threshold 1200'
python app.py daily-summary   # print today's Discord summary; 'daily-summary send' posts it now
```

`approve <id> <drug> <payout>` refuses a payout above 2x the policy's normal payout (top tier if the tier is unknown);
add `force` to confirm a larger one on purpose. The dashboard asks the same question before sending `force_override`.

## Database backups (t327u)

`python app.py backup [folder]` copies the live database with SQLite's online backup API, so it is safe while the
server and poller are running. Copies are named `od_insurance_v2-YYYYMMDD-HHMMSSZ.db` (UTC), checked with
`PRAGMA integrity_check`, made readable by the owner only, and written to `DATA_DIR/backups` (on Railway
`/data/backups`, on the Chromebook `~/od-insurance/backups`) unless you name another folder. Only the newest
`BACKUP_KEEP` copies (default 14) are kept in that folder; older ones are deleted.

- Railway: `railway ssh` then `python app.py backup`. To keep a copy off the volume, download it with
  `railway volume files download /backups/<file> ./<file>` and store it somewhere private.
- Chromebook: `cd ~/od-insurance && venv/bin/python app.py backup`. Daily, with cron:
  `0 4 * * * cd ~/od-insurance && venv/bin/python app.py backup >> backups/backup.log 2>&1`
- Restore: stop the server, copy the backup over `od_insurance_v2.db` (on Railway: `railway volume files upload
  <file> /od_insurance_v2.db --overwrite`), start it again.
- `backups/` and `*.db` are in `.gitignore`; never commit a backup.

## Daily jobs: automatic backup, reserve warning, daily summary (t337u)

The background poller (the one process that holds the poller lock) also runs three daily jobs. Each job marks its day in
the database before it runs, so it never runs twice in one day, even across restarts. All times are TCT (= UTC).

| Setting | Default | What it does |
| --- | --- | --- |
| `backup_auto_enabled` | on | Back up the database once a day (same as `python app.py backup`: online backup, integrity check, newest `BACKUP_KEEP` kept in `DATA_DIR/backups`). Skipped if a backup into that folder already succeeded today. A failure is retried after an hour and sends one Discord alert that day. |
| `backup_time` | `03:30` | When the daily backup runs. |
| `reserve_threshold` | `1000` | Discord warning when the reserve (Xanax in inventory) is below this: once when it drops below, a reminder at most once a day while it stays below, one line when it recovers. |
| `reserve_alerts_enabled` | on | Turns the reserve alerts on or off (the dashboard still shows the reserve). |
| `reserve_source` | `auto` | `auto` = Torn inventory, then your manual count, then the app's records estimate. Or force `inventory`, `manual` or `ledger`. |
| `reserve_manual_count` | not set | A Xanax count you type in. The app keeps it current by adding premiums received and subtracting payouts, refunds and referral rewards since you entered it. `clear` removes it. |
| `summary_enabled` | on | One Discord post a day: policies sold (and premiums), active policies, claims filed/paid/denied and Xanax paid out, open and needs-review claims, unmatched payments, reserve vs threshold, policies expiring in 24h / 24-48h, last backup. |
| `summary_time` | `00:05` | When the summary is posted. |

Change them in the owner dashboard (Settings & Help → Daily jobs) or with `python app.py setting <name> <value>`.

**Where the reserve number comes from.** The app reads your Xanax with the owner key from the Torn API v2
`GET /user/inventory?cat=Drug` (documented as needing a Minimal key; your Limited key is enough; Torn caches it for
15 minutes, so the app reads it every 15 minutes, one call). It counts item 206 (Xanax) you own, not faction-loaned items.
Only your inventory counts: Xanax in a display case, trade, bazaar or faction armory is not included. If Torn can't be read (key problem,
API change), the dashboard and `python app.py reserve` show the Torn error, and the app falls back to your manual count,
then to the estimate from its own records (Xanax received minus paid out, refunded and referral rewards), which doesn't
know your starting stock. Set a manual count if you see the estimate being used.

All three jobs follow the Discord alerts switch (and `NOTIFY_DISABLE` with `backup`, `reserve`, `summary`).
**Send summary now** (dashboard) and `python app.py daily-summary send` post it straight away.

## Security settings (t327u)

- Every response carries a strict Content-Security-Policy (`script-src 'self'`, `style-src 'self'`, no inline
  scripts, styles or handlers; `frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`;
  `connect-src` = this site, the Railway address, `localhost:5000`/`127.0.0.1:5000`, and `PUBLIC_API_BASE` if set),
  plus `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`,
  `Cross-Origin-Opener-Policy` and, over HTTPS, `Strict-Transport-Security: max-age=31536000; includeSubDomains`.
  CORS is unchanged.
- The page's code lives in `static/` (`app.js`, `od-referrals.js`, `od-head.css`, `od-body.css`, `tailwind.css`),
  served by Flask from a fixed list. Do not add script blocks, `onclick=`/`style=` attributes or CDN links to
  `index.html`: the CSP blocks them. Buttons use `data-click="functionName"` (+ optional `data-args='[...]'`).
- Tailwind is compiled, not loaded from a CDN. After adding Tailwind classes to `index.html` or `static/*.js`, run
  `bash tailwind/build.sh` (downloads the Tailwind CLI v3.4.17 into `tailwind/bin/`, which git ignores) and commit
  the new `static/tailwind.css`. Classes built only at run time go in `safelist` in `tailwind/tailwind.config.js`.
- No Google Tag Manager / Analytics.
- Owner dashboard: every `/api/admin/*` call needs the session token; failed owner logins are rate-limited per IP and
  globally (20 failures per 10 minutes). **Log out** (dashboard header) invalidates every open owner session.

## Running the tests (t338u)

The `tests/` folder is an automatic regression suite: owner-only admin routes, one claim per overdose, the strict
CSP and security headers, players' keys never stored or logged, the payout override cap, and the daily jobs. It uses a
temporary database, fake Torn and Discord, and blocks network calls, so it needs no API key, owner key or webhook and
never touches `od_insurance_v2.db`.

On the Chromebook (once; installs pytest into the existing venv only, production is not affected):

```bash
cd ~/od-insurance
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest tests
```

GitHub also runs the same tests on every push and pull request (`.github/workflows/tests.yml`, no secrets used).
Railway ignores both; `install.sh` and `requirements.txt` are unchanged.

## Moving existing Chromebook data to Railway (optional)

Stop the Chromebook server, then upload the database to the volume and redeploy:

```bash
railway volume files upload ~/od-insurance/od_insurance_v2.db /od_insurance_v2.db --overwrite
```

## Discord notifications (optional, t290u)

The owner can get a Discord message when a new claim is filed (automatic, Claim Bot or forwarded event), when a
forwarded event needs attention, and when a new unmatched payment arrives. Notifications are off until a webhook
URL is configured. The URL is never logged and never sent to the browser.

1. In Discord, open your private channel: **Edit Channel → Integrations → Webhooks → New Webhook → Copy Webhook URL**.
2. **Chromebook:** in `~/od-insurance`, run `nano discord_webhook.txt`, paste the URL, save (Ctrl+O, Enter, Ctrl+X),
   then `chmod 600 discord_webhook.txt`. Do not paste the URL anywhere else. `discord_webhook.txt` is git-ignored.
   If the database lives on a data folder (`DATA_DIR`), the file can also be placed there.
3. **Railway:** open the service → **Variables** → add `DISCORD_WEBHOOK_URL` with the URL as the value → deploy.
   The environment variable takes priority over the file.
4. Restart the app (Chromebook) and check:
   ```bash
   venv/bin/python app.py notify-status   # on/off and where the setting came from (never the URL)
   venv/bin/python app.py notify-test     # sends a test message and says whether it worked
   ```
   The log shows `Discord notifications: on` or `Discord notifications: off` at startup. The owner dashboard's
   Settings & Help card shows the same on/off state.

The URL must start with `https://discord.com/api/webhooks/` or `https://discordapp.com/api/webhooks/`. Notifications are
sent in the background after the change is saved, so a Discord outage never affects claims or payments. If Discord
answers "too many requests" (429), that message is dropped.

### What is alerted (t293u)

| Type (`NOTIFY_DISABLE` name) | When |
| --- | --- |
| `policy` | A policy becomes **paid** (payment matched, unmatched payment credited to a policy, `confirm` by the owner). Registering alone does not alert. |
| `claim` | A new claim is filed (automatic check, Claim Bot, forwarded event). Prefixed `[HIGH VALUE ...]` when the payout is at least `NOTIFY_HIGH_CLAIM_XANAX` Xanax (default 50), and `[OVERDOSE X REVIEW]` when the claim is held for an Overdose X check. |
| `forward` | Every newly recorded forwarded event, with its outcome and reason. A forward that files a new claim sends one combined claim alert instead of two messages. |
| `unmatched` | A new unmatched payment. |
| `refund` | A paid policy is rejected by the rules, so a refund is owed. |
| `poller` | The payment poll fails because the owner key is missing, invalid or lacks access, or Torn keeps failing (3 polls in a row). At most once an hour per problem, plus one "recovered" message. The key is never included. |
| `sales` | Sales are paused or resumed from the dashboard or `sales on|off`. |
| `referral` | A customer gets their referral code/link for the first time (not when an existing one is shown again). |

All types are on by default. To switch some off, set the environment variable `NOTIFY_DISABLE` to a comma list, for
example `NOTIFY_DISABLE=policy,forward` (Railway: Variables; Chromebook: export it before starting the app).
`venv/bin/python app.py notify-status` lists the enabled and disabled types.

### Turning alerts on or off, and sending a test (t295u)

- The owner dashboard has a **Discord alerts** switch in **1 · Overview** (next to Policy sales) and in
  **8 · Settings & Help → Notifications**, with a **Send test message** button. They show
  **Webhook: configured / not configured** and **Alerts: ON / OFF**.
- Alerts are **on by default** once the webhook is configured. Turning them off asks for confirmation, keeps the webhook
  as it is, and stops every alert type. Turning on or off posts a short "Discord alerts turned ON/OFF" message to Discord
  (the OFF message is sent before alerts are disabled).
- **Send test message** sends "OD Insurance test notification: Discord alerts are working." and shows Sent, Failed (with
  the reason, never the URL) or Not configured. It works even when alerts are switched off. At most 5 tests per minute.
- If no webhook is configured, the switch and the test button are disabled.
- Terminal (in `~/od-insurance`): `venv/bin/python app.py notify status`, `venv/bin/python app.py notify on`,
  `venv/bin/python app.py notify off`, `venv/bin/python app.py notify-test`. On Railway, use the dashboard buttons.
- `NOTIFY_DISABLE` still switches off individual alert types on top of the main switch.

## Notes

- Railway's `railway.json` (Config as Code) is deprecated and can't be used by new services, so the start command
  lives in `railpack.json`/`Procfile` and the healthcheck/replica settings are set in the dashboard.
- The poller is guarded twice: once per process and by a file lock next to the database, so a second worker or an
  overlapping deployment on the same volume will not run a second poller.
- Torn calls with the owner key are capped at 30 per minute (Torn allows 100). The poller uses at most 21 a minute.
