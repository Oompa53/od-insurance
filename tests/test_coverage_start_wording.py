"""t409u: customer-facing wording says coverage starts immediately upon receipt of your Xanax."""
import os

from conftest import ROOT

HTML = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
JS = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
PHRASE = "Coverage starts immediately upon receipt of your Xanax"


def test_how_it_works_states_immediate_coverage():
    seg = HTML[HTML.index('id="how-simple-1"'):HTML.index('id="how-simple-payout"')]
    assert PHRASE + "!" in seg
    assert "Once your Xanax is received, you're covered!" not in seg


def test_key_rules_state_immediate_coverage():
    seg = HTML[HTML.index('id="key-rules"'):HTML.index('id="customer-bonuses"')]
    assert "You must purchase the policy <strong>before</strong> taking the drug. " + PHRASE + "." in seg
    assert "Coverage starts when the Xanax is received." not in seg


def test_simple_pay_box_states_immediate_coverage():
    assert PHRASE + ". No sign-up needed." in JS
    assert "usually within 15 minutes" not in JS
    assert "starts automatically when the payment arrives" not in JS


def test_no_conflicting_start_wording_left():
    for old in ("usually within 15 minutes", "starts automatically when the payment arrives",
                "Coverage starts when the Xanax is received", "Once your Xanax is received, you're covered"):
        assert old not in HTML and old not in JS, old
