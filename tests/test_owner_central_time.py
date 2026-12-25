"""t391u/t422u: Owner Dashboard timestamps display as Torn date DD/MM/YY + TCT, then US Central (CST/CDT)."""
import calendar
import json
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")


def _src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _ts(y, mo, d, h, mi, s=0):
    return calendar.timegm((y, mo, d, h, mi, s))


def _fmt(values):
    js = _src("static/app.js")
    start = js.index("    const tornDate =")
    end = js.index("    function playerLink(")
    code = js[start:end] + "\nconsole.log(JSON.stringify(INPUT.map(v => fmtCentral(v))));"
    code = "const INPUT = " + json.dumps(values) + ";\n" + code
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True, env=dict(os.environ, TZ="UTC"))
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_central_winter_is_cst():
    assert _fmt([_ts(2026, 12, 17, 23, 58, 6)]) == ["17/12/26 23:58 TCT / 17:58 CST"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_central_summer_is_cdt():
    assert _fmt([_ts(2026, 7, 15, 18, 30)]) == ["15/07/26 18:30 TCT / 13:30 CDT"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_central_dst_transitions_and_rollover():
    # 2026 DST: starts Mar 8 08:00 UTC, ends Nov 1 07:00 UTC. 03:00 UTC Dec 18 is 9 PM CST Dec 17.
    got = _fmt([_ts(2026, 3, 8, 7, 59), _ts(2026, 3, 8, 8, 0), _ts(2026, 11, 1, 6, 59), _ts(2026, 11, 1, 7, 0),
                _ts(2026, 12, 18, 3, 0), None])
    assert got == ["08/03/26 07:59 TCT / 01:59 CST", "08/03/26 08:00 TCT / 03:00 CDT", "01/11/26 06:59 TCT / 01:59 CDT",
                   "01/11/26 07:00 TCT / 01:00 CST", "18/12/26 03:00 TCT / 17/12/26 21:00 CST", "—"]


def test_dashboard_uses_central_and_customer_keeps_tct():
    js = _src("static/app.js")
    assert 'timeZone: "America/Chicago"' in js
    # customer renewal reminders stay in TCT
    assert "ends ${fmtTime(p.end_time)}" in js
    assert "Expired on ${fmtTime(p.end_time)}." in js
    assert js.count("fmtTime(") == 9  # definition + fmtCentral + two customer reminders + t423u coverage lookup (5)
    for needle in ["fmtCentral(c.od_time)", "fmtPolicyTs(p.created_at)", "fmtPolicyTs(p.expiration_at)",   # t420u: Policies shows TCT then Central; OIB-148 Expiration column
                   "fmtCentral(r.created_at)", "fmtCentral(t.created_at)", "fmtCentral(u.event_time)",
                   'uwText("uw-asof", "As of " + fmtCentral(d.generated_at))',
                   "odTct(ts) { return fmtCentral(ts, \"never\"); }"]:
        assert needle in js, needle


def test_no_tct_left_in_dashboard_rendered_times():
    js = _src("static/app.js")
    assert '+ " TCT"' not in js.replace('if (upd) upd.textContent = "Updated " + (d.generated_at ? fmtCentral(d.generated_at) : d.updated_tct + " TCT");', "") \
        .replace('function fmtTime(ts) { return ts ? tornDate(new Date(ts * 1000).toISOString()) + new Date(ts * 1000).toISOString().slice(10, 16).replace("T", " ") + " TCT" : "—"; }', "") \
        .replace("fmtPolicyTs", "")   # t420u: Policies-only dual-time helper, checked in test_policies_dual_time.py
