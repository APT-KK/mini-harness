from cache import memoize

def test_kwargs_in_key():
    @memoize
    def f(x, scale=1):
        return x * scale
    assert f(1, scale=2) == 2
    assert f(1, scale=3) == 3

def test_kwarg_order_irrelevant():
    calls = []
    @memoize
    def g(x, a=0, b=0):
        calls.append(1)
        return x + a + b
    assert g(1, a=1, b=2) == 4
    assert g(1, b=2, a=1) == 4
    assert len(calls) == 1

def test_positional_cache_hit():
    calls = []
    @memoize
    def h(x):
        calls.append(1)
        return x
    h(5); h(5)
    assert len(calls) == 1
