import pytest
from netkit.retry import retry
from netkit.client import Client
from netkit.transport import FakeTransport, TransportError

def test_client_three_attempts():
    t = FakeTransport(fail_times=5)
    with pytest.raises(TransportError):
        Client(t).get("/x")
    assert t.calls == 3

def test_success_on_last_attempt():
    t = FakeTransport(fail_times=2)
    assert Client(t).get("/x") == "ok"

def test_single_attempt():
    calls = []
    @retry(times=1)
    def f():
        calls.append(1)
        raise KeyError("boom")
    with pytest.raises(KeyError):
        f()
    assert len(calls) == 1

def test_unlisted_exception_not_retried():
    calls = []
    @retry(times=3, exceptions=(KeyError,))
    def f():
        calls.append(1)
        raise ValueError("no")
    with pytest.raises(ValueError):
        f()
    assert len(calls) == 1
