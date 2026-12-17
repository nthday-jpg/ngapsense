import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from openai import OpenAIError

from app.core import config
from app.main import app
from app.services import chatbot


def test_unconfigured_chat_returns_503():
    with TestClient(app) as client:
        assert client.post("/chat", json={"message": "Mực nước?"}).status_code == 503


@pytest.mark.parametrize(("output", "message"), [
    ('{"sql":"","message":"Cần mã trạm."}', "Cần mã trạm."),
    ("invalid JSON", "Không tạo được truy vấn"),
])
def test_missing_sql_or_invalid_inference_never_queries(output, message, chatbot_inference, monkeypatch):
    chatbot_inference.return_value = output
    read = Mock()
    monkeypatch.setattr(chatbot, "read_query", read)
    with TestClient(app) as client:
        result = client.post("/chat", json={"message": "Mực nước trạm này?"})
    assert result.status_code == 200 and message in result.json()["answer"]
    read.assert_not_called()
    assert chatbot_inference.call_count == 1


def test_chat_runs_both_steps_and_returns_only_answer(chatbot_inference, monkeypatch):
    sql = "SELECT water_level FROM public.telemetry LIMIT 1"
    query_output = json.dumps({"sql": sql, "message": ""})
    chatbot_inference.side_effect = ["```json\n" + query_output + "\n```", "Mực nước là 0 cm."]
    read = Mock(return_value={"rows": [[0], [None]], "columns": ["water_level"], "truncated": False})
    monkeypatch.setattr(chatbot, "read_query", read)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://openrouter.ai/api/v1")
    question = "Mực nước gần nhất?" + " " * 550
    with TestClient(app) as client:
        assert client.post("/chat", json={"message": question}).json() == {"answer": "Mực nước là 0 cm."}
    read.assert_called_once_with(sql)
    generate_call, explain_call = chatbot_inference.call_args_list
    assert generate_call.kwargs["messages"][1]["content"] == question
    assert generate_call.kwargs["reasoning_effort"] == "low"
    prompt = generate_call.kwargs["messages"][0]["content"]
    assert "latest telemetry timestamp" in prompt and "now() - interval '15 seconds'" in prompt
    assert "sum rain_delta_mm" in prompt
    result = json.loads(explain_call.kwargs["messages"][1]["content"])
    assert result == {"question": question, "sql": sql, **read.return_value}


def test_chat_shows_query_results_when_second_model_call_fails(chatbot_inference, monkeypatch):
    chatbot_inference.side_effect = ['{"sql":"SELECT 1","message":""}', OpenAIError("test timeout")]
    monkeypatch.setattr(chatbot, "read_query", lambda sql: {
        "rows": [[1]], "columns": ["value"], "truncated": False,
    })
    with TestClient(app) as client:
        response = client.post("/chat", json={"message": "Dữ liệu?"})
    assert response.status_code == 200
    assert response.json().keys() == {"answer"}
    assert '"rows": [[1]]' in response.json()["answer"]
