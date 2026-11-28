from cache import memoize

def test_kwargs_differ():
    @memoize
    def scale(x, factor=1):
        return x * factor
    assert scale(2, factor=2) == 4
    assert scale(2, factor=3) == 6
