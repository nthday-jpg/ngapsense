import pytest


@pytest.fixture(autouse=True)
def isolated_api_configuration(monkeypatch):
    # Avoid reading the workspace .env when services.api is first imported.
    monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:8000")
