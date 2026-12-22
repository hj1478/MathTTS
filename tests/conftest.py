import pytest


class _Dict(dict):
    def put(self, key, value, skip_if_exists=False):
        if skip_if_exists and key in self:
            return False
        self[key] = value
        return True


@pytest.fixture(autouse=True)
def the_live_usage_ledger_is_never_reached(monkeypatch):
    # Without this, a test that runs a worker writes made-up spending to the deployed app's modal.Dict.
    try:
        from backend import modal_app
    except ModuleNotFoundError:   # modal is not installed
        return
    monkeypatch.setattr(modal_app, "usage", _Dict())
