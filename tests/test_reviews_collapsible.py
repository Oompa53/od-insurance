"""t451u: the public "What Customers Say" reviews are a collapsible card right above Select Your Policy."""
import re

from conftest import ROOT

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
SEC_START = '<section id="testimonials"'


def section():
    i = HTML.index(SEC_START)
    return HTML[i:HTML.index("</section>", i)]


def test_reviews_moved_right_above_select_your_policy():
    assert HTML.count(SEC_START) == 1
    t = HTML.index(SEC_START)
    t_end = HTML.index("</section>", t)
    buy = HTML.index('<div id="buy-a-policy">')
    assert t < t_end < buy
    between = HTML[t_end + len("</section>"):buy]
    assert between.strip() == "", between                      # nothing between the reviews and Select Your Policy
    assert t < HTML.index('<section id="share-testimonial"')   # simple-mode feedback form still follows Select Your Policy
    assert HTML.index('<div id="sales-banner"') < t            # sales-paused banner stays on top
    contact = HTML.index('<section id="contact"')
    assert "testimonials" not in HTML[HTML.index('<section id="owner-dashboard"'):contact].split("</section>")[-1]


def test_reviews_are_a_collapsible_card_closed_by_default():
    seg = section()
    assert 'class="hidden collapsible-card card rounded-xl p-6 mb-8"' in seg   # still hidden until approved reviews exist
    assert '<h2 id="testimonials-title"' in seg and "What Customers Say" in seg
    assert 'id="testimonials-count"' in seg
    btn = re.search(r'<button[^>]*id="toggle-testimonials"[^>]*>', seg).group(0)
    assert 'data-click="toggleCollapsible"' in btn and "data-args='[\"testimonials\"]'" in btn
    assert 'aria-expanded="false"' in btn and 'aria-controls="testimonials-body"' in btn
    assert 'aria-labelledby="testimonials-title"' in btn and 'type="button"' in btn
    assert 'store-section-chevron' in seg
    assert '<div id="testimonials-body" class="collapse-body" hidden>' in seg
    assert seg.index('id="testimonials-body"') < seg.index('id="testimonials-list"')
    assert 'onclick=' not in seg and 'style=' not in seg and '<script' not in seg


def test_review_cards_unchanged_and_count_filled():
    seg = JS[JS.index("async function loadTestimonials("):JS.index("function updateTestimonialForm(")]
    assert '<figure class="bg-slate-800/50 rounded p-3" data-testimonial="${Number(t.id)}">' in seg
    assert "<blockquote class=\"text-slate-200\">&ldquo;${t.text}&rdquo;</blockquote>" in seg
    assert 'sec.classList.add("hidden")' in seg and 'sec.classList.remove("hidden")' in seg
    assert '" review" : " reviews"' in seg and '"testimonials-count"' in seg
    # the generic strict-CSP collapsible handler drives the toggle
    assert 'function toggleCollapsible(secId)' in JS and 'document.getElementById("toggle-" + secId)' in JS
