import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from app.main import app
from app.services import chatbot


def test_chat_requires_auth_and_valid_message(admin_headers):
    with TestClient(app) as client:
        assert client.post("/chat", json={"message": "Mực nước?"}).status_code == 401
        assert client.post("/chat", headers={"Authorization": "Bearer invalid"}, json={"message": "Mưa?"}).status_code == 401
        for message in (" \n ", "a" * 501):
            assert client.post("/chat", headers=admin_headers, json={"message": message}).status_code == 422
        assert client.post("/chat", headers=admin_headers, json={"message": "Mưa?"}).status_code == 503


@pytest.mark.parametrize(("output", "message"), [
    ('{"sql":null,"message":"Câu hỏi ngoài dữ liệu."}', "Câu hỏi ngoài dữ liệu."),
    ('{"sql":" ","message":null}', None),
    ("invalid JSON", None),
    (None, None),
])
def test_missing_sql_or_bad_inference_stops_without_query(output, message, admin_headers, chatbot_inference, monkeypatch):
    def unexpected_query(*_):
        pytest.fail("PostgreSQL was called without a generated query")

    monkeypatch.setattr(chatbot, "_read_query", unexpected_query)
    chatbot_inference.return_value = output
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": " Câu hỏi? "})
    assert response.status_code == 200 and response.json()["sql"] is None
    first_message = chatbot_inference.call_args.kwargs["messages"][-1]["content"]
    assert json.loads(first_message) == {"question": "Câu hỏi?", "device_id": None}
    assert chatbot_inference.call_count == 1
    if message:
        assert response.json()["answer"] == message


def test_invalid_database_url_skips_inference(admin_headers, chatbot_inference, monkeypatch):
    monkeypatch.setenv("CHATBOT_DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1/postgres")
    with TestClient(app, headers=admin_headers) as client:
        assert client.post("/chat", json={"message": "Mưa?"}).status_code == 503
    chatbot_inference.assert_not_called()


def test_chat_supports_models_without_temperature(admin_headers, chatbot_inference, monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE_ZERO", "false")
    chatbot_inference.return_value = '{"sql":null,"message":"Thiếu dữ liệu."}'
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mưa?"})
    assert response.json() == {"answer": "Thiếu dữ liệu.", "sql": None}
    chatbot_inference.assert_called_once()


def test_chat_returns_safe_failure_when_inference_is_unavailable(admin_headers, chatbot_inference):
    chatbot_inference.side_effect = APIConnectionError(
        message="private inference failure", request=httpx.Request("POST", "https://example.invalid")
    )
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mưa?"})
    assert response.status_code == 200 and response.json()["sql"] is None
    assert "private inference failure" not in response.text
    assert chatbot_inference.call_count == 1


def test_chat_returns_query_results_when_second_inference_fails(admin_headers, chatbot_inference, monkeypatch):
    sql = "SELECT water_level FROM public.telemetry LIMIT 1"
    monkeypatch.setattr(chatbot, "_read_query", lambda *_: (["water_level"], [(0,)], False))
    chatbot_inference.side_effect = [
        json.dumps({"sql": sql, "message": None}),
        APIConnectionError(request=httpx.Request("POST", "https://example.invalid")),
    ]
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mực nước?"})
    assert response.status_code == 200 and response.json()["sql"] == sql
    answer = response.json()["answer"]
    assert "water_level" in answer and "0" in answer and chatbot_inference.call_count == 2
