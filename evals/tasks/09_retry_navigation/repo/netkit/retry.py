import functools
import time


def retry(times=3, delay=0.0, exceptions=(Exception,)):
    """Call the function up to `times` attempts in total, retrying on `exceptions`.

    Exceptions not listed propagate immediately. After the final failed attempt
    the last exception is re-raised.
    """
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(times - 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    if delay:
                        time.sleep(delay)
            raise last_exc
        return wrapper
    return decorator
