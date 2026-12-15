"""Daily jobs: settings, reserve threshold alerts, automatic backup (once a day, guarded), daily summary, and the
rule that only the poller thread runs them (never imports, tests or the CLI)."""
import datetime
import glob
import os
import sqlite3
import threading
import time

import pytest

import conftest
from conftest import A, ROOT, TMP, sent


def at(y, mo, d, h, mi):
    return int(datetime.datetime(y, mo, d, h, mi, tzinfo=datetime.timezone.utc).timestamp())


def setting(k):
    cn = A.db()
    v = A.get_setting(cn, k)
    cn.close()
    return v


def test_defaults():
    cn = A.db()
    vals = [A.daily_setting(cn, k) for k in ("reserve_threshold", "backup_auto_enabled", "backup_time", "summary_enabled",
                                             "summary_time", "reserve_alerts_enabled", "reserve_source")]
    cn.close()
    assert vals == [1000, True, "03:30", True, "00:05", True, "auto"]


def test_settings_route_validates_and_needs_owner(client, owner_headers):
    assert client.post("/api/admin/daily/settings", json={"reserve_threshold": 900}).status_code == 401
    assert client.get("/api/admin/daily").status_code == 401
    for k, v in (("reserve_threshold", -5), ("reserve_threshold", "abc"), ("backup_time", "24:00"), ("summary_time", "7")):
        r = client.post("/api/admin/daily/settings", headers=owner_headers, json={k: v})
        assert r.status_code == 400, (k, v)
    assert client.get("/api/admin/daily", headers=owner_headers).status_code == 200


def _reading(n, t):
    conftest.INVENTORY["items"] = [{"id": 206, "amount": n, "equipped": False, "name": "Xanax", "faction_owned": False, "uid": None}]
    cn = A.db()
    A.refresh_reserve_inventory(cn, t, force=True)
    r = A.reserve_check_alert(cn, t)
    cn.close()
    return r


def test_reserve_threshold_alerts(placeholder_webhook):
    cn = A.db()
    with cn:
        A._set_setting(cn, "reserve_alert_state", "ok")
    cn.close()
    sent()
    t0 = int(time.time()) + 100000
    assert _reading(1500, t0) is None and sent() == []
    assert _reading(990, t0 + 60) == "below"
    msgs = sent()
    assert len(msgs) == 1 and "990" in msgs[0] and "1,000" in msgs[0]
    assert _reading(950, t0 + 3600) is None and sent() == []          # no spam
    assert _reading(1000, t0 + 200000) == "recovered" and len(sent()) == 1
    assert setting("reserve_alert_state") == "ok"
    assert "placeholder-not-a-webhook" not in "".join(msgs)


def test_daily_backup_once_a_day_and_guarded():
    bdir = os.path.join(TMP, "backups")
    before = set(glob.glob(os.path.join(bdir, "*.db")))
    cn = A.db()
    d1 = at(2031, 3, 4, 3, 0)
    assert A.daily_backup_tick(cn, d1) is None                          # before 03:30
    assert A.daily_backup_tick(cn, d1 + 31 * 60) == "ok"
    assert A.daily_backup_tick(cn, d1 + 5 * 3600) is None               # same day: skipped
    new = sorted(set(glob.glob(os.path.join(bdir, "*.db"))) - before)
    assert len(new) == 1
    assert sqlite3.connect(new[0]).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    cn.close()
    res = []

    def worker():
        cx = A.db()
        try:
            res.append(A.daily_backup_tick(cx, d1 + 86400 + 3600))
        finally:
            cx.close()

    ths = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert res.count("ok") == 1, res


def test_daily_summary_once_a_day(placeholder_webhook):
    cn = A.db()
    with cn:
        A._set_setting(cn, "summary_day", "2031-04-30")
    sent()
    assert A.daily_summary_tick(cn, at(2031, 5, 1, 0, 2)) is None and sent() == []
    assert A.daily_summary_tick(cn, at(2031, 5, 1, 0, 6)) == "sent"
    msgs = sent()
    assert len(msgs) == 1 and "daily summary" in msgs[0]
    assert A.daily_summary_tick(cn, at(2031, 5, 1, 9, 0)) is None and sent() == []
    txt = A.daily_summary_text(cn, int(time.time()))
    cn.close()
    assert len(txt) < A.DISCORD_MAX_CONTENT
    assert conftest.OWNER_KEY not in txt and "placeholder-not-a-webhook" not in txt


def test_daily_tick_runs_the_three_jobs():
    out = A.daily_tick()
    assert isinstance(out, dict) and set(out) == {"reserve", "backup", "summary"}


def test_only_the_poller_runs_daily_jobs():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    loop = src[src.index("def poller_loop():"):src.index("def start_background():")]
    assert "daily_tick()" in loop
    assert "daily_tick" not in src[src.index("def poll_once("):src.index("def poller_loop():")]
    assert not any(t.name == "od-poller" for t in threading.enumerate())
    assert {"backup", "reserve", "summary"} <= set(A.NOTIFY_KINDS)
