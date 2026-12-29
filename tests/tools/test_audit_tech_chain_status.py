import pytest

from tools import tech_chain_check


@pytest.mark.parametrize("target_present,expected", [(False, 1), (True, 0)])
def test_tech_chain_exit_code_requires_the_requested_unit(monkeypatch, target_present, expected):
    clock = iter(range(100))
    monkeypatch.setattr(tech_chain_check.time, "monotonic", lambda: float(next(clock)))
    monkeypatch.setattr(tech_chain_check.time, "sleep", lambda delay: None)
    monkeypatch.setattr(tech_chain_check, "MAX_MINUTES", 0.1)
    monkeypatch.setattr(tech_chain_check, "UNIT", "女妖")

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url):
            ref = "terran/banshee" if target_present else "terran/scv"
            payload = {"running": True, "units": [{"owner": 0, "type_ref": ref}], "buildings": []}
            return type("Response", (), {"json": lambda self: payload})()

    monkeypatch.setattr(tech_chain_check.httpx, "Client", Client)
    assert tech_chain_check.main() == expected
