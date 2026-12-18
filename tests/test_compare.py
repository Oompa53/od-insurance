"""t401u: the Compare Policies section was removed from the website."""
from conftest import A, ROOT

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")


def test_compare_policies_section_removed():
    for needle in ('id="compare-policies"', "Compare Policies", 'id="compare-pickers"', 'id="compare-table"',
                   '["compare-policies"]', "toggle-compare-policies"):
        assert needle not in HTML, needle


def test_compare_policies_js_removed():
    for needle in ("renderComparePickers", "renderCompareTable", "compareChanged", "compare-pickers", "compare-table",
                   "t340u: policy comparison"):
        assert needle not in JS, needle


def test_feedback_section_follows_select_your_policy():
    share = HTML.index('<section id="share-testimonial"')
    buy_end = HTML.index("\n  </div>", HTML.index('<div class="mb-10" id="policy-cards">'))
    assert buy_end < share < HTML.index('<section id="customer-status"')


def test_no_compare_route():
    assert not any("compare" in str(r.rule) for r in A.app.url_map.iter_rules())
