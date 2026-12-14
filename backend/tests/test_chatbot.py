import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, omit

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
    assert first_message == "Câu hỏi?"
    assert chatbot_inference.call_count == 1
    if message:
        assert response.json()["answer"] == message


@pytest.mark.parametrize("question", [
    "Có những trạm nào đang offline?",
    "Trạm nào có mực nước cao nhất trong 2 giờ qua?",
])
def test_chat_sample_questions_use_model_for_both_steps(question, chatbot_inference, monkeypatch):
    sql = "SELECT device_id FROM public.stations LIMIT 1"
    answer = "Kết quả có trạm nha-hao."
    chatbot_inference.side_effect = [json.dumps({"sql": sql, "message": None}), answer]

    def read_query(_, executed_sql):
        assert executed_sql == sql and chatbot_inference.call_count == 1
        return ["device_id"], [("nha-hao",)], False

    monkeypatch.setattr(chatbot, "_read_query", read_query)
    assert chatbot.answer_question(question).model_dump() == {"answer": answer, "sql": sql}
    assert chatbot_inference.call_count == 2
    first, second = chatbot_inference.call_args_list
    assert first.kwargs["messages"][-1]["content"] == question
    assert json.loads(second.kwargs["messages"][-1]["content"])["rows"] == [["nha-hao"]]


def test_chat_returns_safe_failure_when_inference_is_unavailable(admin_headers, chatbot_inference):
    chatbot_inference.side_effect = APIConnectionError(
        message="private inference failure", request=httpx.Request("POST", "https://example.invalid")
    )
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mưa?"})
    assert response.status_code == 200 and response.json()["sql"] is None
    assert "private inference failure" not in response.text
    assert chatbot_inference.call_count == 1


def test_invalid_inference_url_fails_only_chat(admin_headers, chatbot_inference, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://inference.example.invalid:invalid/v1")
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mưa?"})
        assert response.status_code == 503
        assert "example.invalid" not in response.text
        assert client.get("/openapi.json").status_code == 200
    chatbot_inference.assert_not_called()


@pytest.mark.parametrize(("base_url", "reasoning_effort"), [
    ("https://openrouter.ai/api/v1", "low"),
    ("https://inference.example.invalid/v1", omit),
])
def test_chat_passes_model_limits_for_both_calls(base_url, reasoning_effort, admin_headers, chatbot_inference, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    sql = "SELECT COUNT(*) AS station_count FROM public.stations"
    monkeypatch.setattr(chatbot, "_read_query", lambda *_: (["station_count"], [(2,)], False))
    chatbot_inference.side_effect = [json.dumps({"sql": sql, "message": None}), "Có 2 trạm."]

    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Có bao nhiêu trạm?"})

    assert response.status_code == 200
    assert response.json() == {"sql": sql, "answer": "Có 2 trạm."}
    requests = [call.kwargs for call in chatbot_inference.call_args_list]
    assert [request["max_completion_tokens"] for request in requests] == [2048, 1024]
    assert [request["reasoning_effort"] for request in requests] == [reasoning_effort, reasoning_effort]


def test_chat_returns_query_results_when_second_inference_fails(admin_headers, chatbot_inference, monkeypatch):
    sql = "SELECT water_level FROM public.telemetry LIMIT 1"
    monkeypatch.setattr(chatbot, "_read_query", lambda *_: (["water_level"], [(0,)], False))
    chatbot_inference.side_effect = [
        "```json\n" + json.dumps({"sql": sql, "message": None}) + "\n```",
        APIConnectionError(request=httpx.Request("POST", "https://example.invalid")),
    ]
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mực nước?"})
    assert response.status_code == 200 and response.json()["sql"] == sql
    answer = response.json()["answer"]
    data = json.loads(answer.split("```json\n", 1)[1].removesuffix("\n```"))
    assert data == {"columns": ["water_level"], "rows": [[0]], "truncated": False}
    assert chatbot_inference.call_count == 2


def test_chat_bounds_large_results_for_inference_and_fallback(admin_headers, chatbot_inference, monkeypatch):
    sql = "SELECT water_level FROM public.telemetry"
    oversize = "mưa" * chatbot.RESULT_BYTES
    monkeypatch.setattr(chatbot, "_read_query", lambda *_: (["water_level"], [(0,), (oversize,)], False))

    def complete(**request):
        content = request["messages"][-1]["content"]
        if content == "Mưa?":
            return json.dumps({"sql": sql, "message": None})
        result = json.loads(content)
        assert result["rows"] == [[0]] and result["truncated"] is True
        assert len(content.encode()) < chatbot.RESULT_BYTES
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))

    chatbot_inference.side_effect = complete
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": "Mưa?"})
    answer = response.json()["answer"]
    data = json.loads(answer.split("```json\n", 1)[1].removesuffix("\n```"))
    assert data == {"columns": ["water_level"], "rows": [[0]], "truncated": True}
    assert oversize not in response.text
    assert chatbot_inference.call_count == 2
