from shop.checkout import checkout

def test_checkout():
    assert checkout([(100, 1)], 0.1)["total"] == 110.0
