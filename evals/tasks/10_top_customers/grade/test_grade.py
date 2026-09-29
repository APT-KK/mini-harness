from report import top_customers

ORDERS = [
    {"customer": "ann", "amount": 50}, {"customer": "bob", "amount": 70},
    {"customer": "ann", "amount": 40}, {"customer": "cat", "amount": 90},
    {"customer": "dan", "amount": 90}, {"customer": "eve", "amount": 10},
]

def test_ranking_and_ties():
    assert top_customers(ORDERS, 3) == [("ann", 90), ("cat", 90), ("dan", 90)]

def test_n_larger_than_customers():
    assert len(top_customers(ORDERS, 10)) == 5
    assert top_customers(ORDERS, 10)[-1] == ("eve", 10)

def test_empty():
    assert top_customers([], 3) == []
