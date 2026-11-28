class TransportError(Exception):
    pass


class FakeTransport:
    """Fails `fail_times` times, then returns the response."""

    def __init__(self, fail_times=0, response="ok"):
        self.fail_times = fail_times
        self.response = response
        self.calls = 0

    def send(self, request):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise TransportError(f"attempt {self.calls} failed")
        return self.response
