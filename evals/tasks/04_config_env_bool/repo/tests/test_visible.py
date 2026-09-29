from app.server import create_server

def test_debug_false():
    assert create_server({"APP_DEBUG": "false"})["debug"] is False
