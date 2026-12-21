"""OIB-134: the Policy sales and Discord alerts controls sit at the top of the Owner Dashboard."""
import re
from collections import Counter

from conftest import ROOT

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

BLOCK_START = '<div id="od-overview-status" class="od-overview">'


def block():
    i = HTML.index(BLOCK_START)
    return HTML[i:HTML.index('<nav id="od-secnav"', i)]


def test_sales_and_discord_controls_are_at_the_top_of_the_owner_dashboard():
    assert HTML.count(BLOCK_START) == 1
    dash = HTML.index('<section id="owner-dashboard"')
    status = HTML.index(BLOCK_START)
    assert dash < HTML.index('<p id="dash-status"') < status
    # above the sticky section nav, the Overview heading, the visitor counter, Needs attention and At a glance
    for later in ('<nav id="od-secnav"', 'id="od-sec-overview"', 'id="od-visit-counter"',
                  'id="od-attention"', 'id="dash-summary"', '<div id="dash-ops">'):
        assert status < HTML.index(later), later
    # the block ends right before the section nav: nothing else sits between it and the nav
    b = block()
    assert b.rstrip().endswith("</div>")
    assert HTML[HTML.index(BLOCK_START) + len(b):].lstrip().startswith('<nav id="od-secnav"')


def test_controls_keep_their_ids_wording_and_handlers():
    b = block()
    for s in ('<span class="od-ov-label">Policy sales</span>', 'id="od-sales-state"',
              'id="od-sales-btn" data-click="toggleSales"',
              "Same switch as the Sales button in the page header. Paused sales block new purchases only; "
              "existing policies, payments and claims keep working.",
              '<span class="od-ov-label">Discord alerts</span>', 'id="od-ov-notify-state"',
              'id="od-ov-notify-btn" data-click="toggleDiscordAlerts"', 'id="od-ov-notify-hook"',
              'id="od-ov-notify-msg"'):
        assert s in b, s
    # Settings & Help keeps its own copies
    assert 'id="od-sales-state-2"' in HTML and 'id="od-notify-toggle"' in HTML


def test_no_duplicate_ids_and_strict_csp():
    ids = re.findall(r'\sid="([^"]+)"', HTML)
    assert [k for k, v in Counter(ids).items() if v > 1] == []
    for i in ("od-overview-status", "od-sales-state", "od-sales-btn", "od-ov-notify", "od-ov-notify-state",
              "od-ov-notify-btn", "od-ov-notify-hook", "od-ov-notify-msg"):
        assert ids.count(i) == 1, i
    b = block()
    assert " style=" not in b and " onclick" not in b and "<script" not in b
    assert 'document.getElementById("od-sales-btn")' in JS and '"od-ov-notify-btn"' in JS
