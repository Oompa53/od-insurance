"""t419u/t420u: Owner Dashboard Policies section timestamps show date + TCT, then US Central (CST/CDT)."""
import calendar
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")


def _src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _ts(y, mo, d, h, mi):
    return calendar.timegm((y, mo, d, h, mi, 0))


def _fmt(values):
    js = _src("static/app.js")
    start = js.index("    function fmtTime(ts)")
    end = js.index("    function playerLink(")
    code = ("const INPUT = " + json.dumps(values) + ";\n" + js[start:end]
            + "\nconsole.log(JSON.stringify(INPUT.map(v => fmtPolicyTs(v))));")
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True, env=dict(os.environ, TZ="UTC"))
    return json.loads(out.stdout)


def _policies_block(js):
    s = js.index('document.getElementById("dash-policies").innerHTML = dashTable(')
    return js[s:js.index('"No policies match.");', s)]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_same_day_winter_cst():
    assert _fmt([_ts(2026, 12, 20, 14, 4)]) == ["2026-12-20 14:04 TCT / 08:04 CST"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_same_day_summer_cdt():
    assert _fmt([_ts(2026, 7, 15, 18, 30)]) == ["2026-07-15 18:30 TCT / 13:30 CDT"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_cross_midnight_shows_central_date():
    assert _fmt([_ts(2026, 12, 20, 2, 15), _ts(2026, 7, 15, 3, 5)]) == [
        "2026-12-20 02:15 TCT / 2026-12-19 20:15 CST", "2026-07-15 03:05 TCT / 2026-07-14 22:05 CDT"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_dst_transitions_midnight_and_empty():
    got = _fmt([_ts(2026, 3, 8, 8, 0), _ts(2026, 11, 1, 7, 0), _ts(2026, 12, 20, 6, 0), _ts(2026, 12, 21, 0, 0), None, 0])
    assert got == ["2026-03-08 08:00 TCT / 03:00 CDT", "2026-11-01 07:00 TCT / 01:00 CST",
                   "2026-12-20 06:00 TCT / 00:00 CST", "2026-12-21 00:00 TCT / 2026-12-20 18:00 CST", "—", "—"]


def test_policies_table_uses_dual_time_for_created_and_activated():
    block = _policies_block(_src("static/app.js"))
    assert '"Created", "Activated"' in block
    assert "${fmtPolicyTs(p.created_at)" in block and "${fmtPolicyTs(p.paid_at)}" in block
    assert "fmtCentral(" not in block and "fmtTime(" not in block


def test_other_dashboard_sections_unchanged():
    js = _src("static/app.js")
    assert js.count("fmtPolicyTs(") == 3   # definition + Created + Activated in the Policies table
    for needle in ["fmtCentral(c.od_time)", "fmtCentral(p.expires_at)", "fmtCentral(r.created_at)", "fmtCentral(u.event_time)"]:
        assert needle in js, needle


def test_csp_intact():
    html = _src("index.html")
    assert not re.search(r"\son(click|load|change|submit)=", html)
    assert "<script>" not in html
