import pytest
from pager import paginate, page_count

def test_pages():
    items = list(range(25))
    assert paginate(items, 1, 10) == list(range(10))
    assert paginate(items, 2, 10) == list(range(10, 20))
    assert paginate(items, 3, 10) == [20, 21, 22, 23, 24]
    assert paginate(items, 4, 10) == []

def test_page_count():
    assert page_count(list(range(25)), 10) == 3
    assert page_count(list(range(20)), 10) == 2
    assert page_count([], 10) == 0

def test_invalid():
    with pytest.raises(ValueError):
        paginate([1], 0)
