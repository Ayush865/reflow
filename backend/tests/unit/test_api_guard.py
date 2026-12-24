"""The API has no login, so a page from another site must not be able to use it."""

import pytest
from fastapi.testclient import TestClient

from reflow.api.app import create_app
from reflow.settings import Settings

UI = "127.0.0.1:3400"


@pytest.fixture(scope="module")
def client():
    settings = Settings(cors_origins=("http://localhost:5173",))
    # Not entered as a context manager, so no service is started or needed.
    return TestClient(create_app(settings), base_url=f"http://{UI}")


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "http://127.0.0.1:8000"},  # another local app is another site
        {"Origin": "null"},
        {"Host": "evil.example"},
        {"Host": "evil.example", "Origin": "http://evil.example"},
    ],
)
def test_other_sites_cannot_write(client, headers):
    response = client.post("/api/v1/no-such-route", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden_origin"


@pytest.mark.parametrize(
    "headers", [{}, {"Origin": f"http://{UI}"}, {"Origin": "http://localhost:5173"}]
)
def test_the_ui_and_command_line_tools_can(client, headers):
    # 404 means that the request passed the guard and reached routing.
    assert client.post("/api/v1/no-such-route", headers=headers).status_code == 404


def test_a_rebound_host_name_cannot_read_either(client):
    assert client.get("/health/live", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/health/live").status_code == 200
