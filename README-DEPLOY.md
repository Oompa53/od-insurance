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
