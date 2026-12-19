"""Owner Dashboard: the Policies box sits immediately above the Filters box."""
import os
import re

from conftest import ROOT

HTML = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()


def test_policies_box_immediately_above_filters():
    dash = HTML[HTML.index('<section id="owner-dashboard"'):]
    assert dash.count('id="od-sec-policies"') == 1
    assert dash.count('id="dash-filters"') == 1
    pol = dash.index('id="od-sec-policies"')
    flt = dash.index('id="dash-filters"')
    assert pol < flt
    # nothing but the closing of the Policies card between the two
    between = dash[pol:flt]
    assert between.count('id="od-sec-') == 1
    assert between.count('<form') <= 1 and 'od-group-label' not in between
    tail = between[between.rindex('id="dash-policies-page"'):]
    assert re.fullmatch(r'id="dash-policies-page" class="od-pager"></div>\s*</div>\s*</div>\s*<form ', tail), tail


def test_policies_box_moved_out_of_payments_group():
    pending = HTML.index('id="od-sec-pending"')
    overdoses = HTML.index('id="od-sec-overdoses"')
    assert pending < overdoses
    assert 'id="od-sec-policies"' not in HTML[pending:overdoses]
    assert HTML.index('id="owner-stats"') < HTML.index('id="od-sec-policies"')
