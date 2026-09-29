from pathlib import Path
import shop.pricing as pricing
from shop.checkout import checkout
from shop.reports import daily_report

def test_new_name():
    assert pricing.compute_total([(10, 2)], 0.5) == 30.0

def test_old_name_gone():
    assert not hasattr(pricing, "calc_total")
    for f in Path("shop").rglob("*.py"):
        assert "calc_total" not in f.read_text(), f

def test_callers_still_work():
    assert checkout([(100, 1)], 0.1)["total"] == 110.0
    assert daily_report([[(10, 1)], [(5, 2)]])["revenue"] == 20
