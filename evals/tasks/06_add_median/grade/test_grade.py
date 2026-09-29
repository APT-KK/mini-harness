import pytest
from stats import median

def test_odd():
    assert median([3, 1, 2]) == 2

def test_even():
    assert median([4, 1, 3, 2]) == 2.5

def test_single():
    assert median([5]) == 5

def test_no_mutation():
    data = [3, 1, 2]
    median(data)
    assert data == [3, 1, 2]

def test_empty():
    with pytest.raises(ValueError):
        median([])
