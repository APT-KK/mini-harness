from netkit.client import Client
from netkit.transport import FakeTransport

def test_succeeds_on_third_attempt():
    t = FakeTransport(fail_times=2)
    assert Client(t).get("/x") == "ok"
    assert t.calls == 3
