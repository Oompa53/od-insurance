"""t405u: choosing a policy category opens every offering in it, as if Select had been pressed on each card."""
import os

from conftest import ROOT

JS = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
HTML = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()


def test_category_open_opens_all_offerings():
    assert "function openCategoryOfferings(secId)" in JS
    # category header/chevron (user toggle) and the Policy Types quick-nav pills both open the offerings
    assert "if (open && byUser !== false && typeof openCategoryOfferings === \"function\") openCategoryOfferings(secId);" in JS
    assert "setSectionOpen(id.slice(8), true); openCategoryOfferings(id.slice(8));" in JS
    assert "sec.ids.forEach(id =>" in JS


def test_multiple_cards_can_be_open_and_close_is_per_card():
    assert "const categoryOpenIds = new Set();" in JS
    assert "const isCardOpen = id => selectedPolicyId === id || categoryOpenIds.has(id);" in JS
    assert "const selected = isCardOpen(p.id);" in JS
    assert "categoryOpenIds.delete(id);" in JS
    assert "if (isCardOpen(id)) return;" in JS


def test_same_storefront_for_customer_and_owner():
    # one shared storefront (#policy-cards) serves the simple customer page and the owner/full page
    assert HTML.count('id="policy-cards"') == 1
    for sec in ("single-dose", "stack-jump", "weekly", "monthly"):
        assert 'data-quicknav-section="%s"' % sec in HTML
