import os
import sample_config

def test_config_defaults(monkeypatch):
    monkeypatch.setenv("API_ID", "12345")
    monkeypatch.setenv("SUDO_USERS_ID", "100 200 -300 invalid")
    monkeypatch.setenv("LOG_GROUP_ID", "")
    monkeypatch.setenv("APPROVED_CHATS_ONLY", "False")

    assert sample_config._get_int("API_ID") == 12345
    assert sample_config._get_int("LOG_GROUP_ID") == 0
    assert sample_config._get_int("INVALID_VAR", 500) == 500

    sudo_ids = [
        int(x)
        for x in os.environ.get("SUDO_USERS_ID", "").split()
        if x.isdigit() or (x.startswith("-") and x[1:].isdigit())
    ]
    assert sudo_ids == [100, 200, -300]
