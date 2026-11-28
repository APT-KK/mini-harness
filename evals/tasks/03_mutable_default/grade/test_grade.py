from cart import Cart

def test_independent_carts():
    a = Cart(); a.add("apple", 1.5, 2)
    b = Cart()
    assert b.items == []
    assert a.total() == 3.0

def test_initial_items_not_shared():
    start = [{"name": "x", "price": 2, "qty": 1}]
    c = Cart(start)
    c.add("y", 1)
    assert c.total() == 3
