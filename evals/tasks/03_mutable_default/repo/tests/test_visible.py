from cart import Cart

def test_independent():
    a = Cart()
    a.add("apple", 1.0)
    assert Cart().items == []
