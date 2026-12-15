"""Policy comparison calculator: display only, numbers come from the card catalog (no copied values)."""
import re

from conftest import A, ROOT

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
SEG = JS[JS.index("// ---- t340u: policy comparison"):JS.index("// ---- t340u: customer testimonials")]


def test_section_markup():
    assert 'id="compare-policies"' in HTML and 'data-click="toggleCollapsible" data-args=\'["compare-policies"]\'' in HTML
    assert HTML.index('id="buy-a-policy"') < HTML.index('id="compare-policies"') < HTML.index('id="customer-status"')
    assert 'id="compare-pickers"' in HTML and 'id="compare-table"' in HTML


def test_uses_the_catalog_only():
    for name in ("policies", "costOf(p, m)", "getDurationHours(p)", "p.standardPayout", "p.odxPayout", "p.tiers", "p.maxClaims", "p.multipliers"):
        assert name in SEG, name
    code = re.sub(r'"[^"\n]*"|\x60[^\x60]*\x60', '""', SEG)          # ignore text in strings
    numbers = set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", code))
    assert numbers <= {"0", "1", "2", "3", "24"}, numbers                 # no premium / payout numbers copied in


def test_strict_csp_handlers():
    assert 'data-change="compareChanged"' in SEG and "function compareChanged(" in SEG
    assert not re.search(r"\son[a-z]+=", SEG) and "style=" not in SEG


def test_backend_catalog_untouched_by_display():
    # the comparison is front-end only: no new route, and the server's price list is what /api/register accepts
    assert not any("compare" in str(r.rule) for r in A.app.url_map.iter_rules())
