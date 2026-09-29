from report import top_customers

def test_basic():
    orders = [{"customer": "a", "amount": 10}, {"customer": "b", "amount": 5}]
    assert top_customers(orders, 1) == [("a", 10)]
