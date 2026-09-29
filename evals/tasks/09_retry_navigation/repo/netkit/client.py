from .auth import bearer
from .retry import retry
from .transport import TransportError

MAX_ATTEMPTS = 3


class Client:
    def __init__(self, transport, token=None):
        self.transport = transport
        self.headers = bearer(token) if token else {}

    @retry(times=MAX_ATTEMPTS, exceptions=(TransportError,))
    def get(self, path):
        return self.transport.send({"method": "GET", "path": path, "headers": self.headers})
