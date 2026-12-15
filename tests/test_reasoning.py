from io import BytesIO
import json
from unittest.mock import Mock

from pydantic import ValidationError
import pytest

from src.agents.contracts import Plan, Review
from src.agents.reasoning import create_reasoner
from src.config import Settings
from src.schemas import Scope


def test_ollama_uses_local_structured_chat(monkeypatch):
    settings = Settings(_env_file=None, llm_provider="ollama", llm_model="qwen3.5:9b-q4_K_M",
                        google_api_key=None, ollama_url="http://localhost:11434",
                        ollama_source_editions={"demo-legal"})
    connection = Mock()
    body = {"done": True, "message": {"content": '{"tasks":[{"worker":"legal","query":"Find RERA Section 13"}]}'}}
    response = BytesIO(json.dumps(body).encode())
    response.status = 200
    connection.getresponse.return_value = response
    client = Mock(return_value=connection)
    monkeypatch.setattr("src.agents.reasoning.HTTPConnection", client)

    plan = create_reasoner(settings).plan("What does the RERA Act say?", Scope(state="IN-TN"))

    client.assert_called_once_with("127.0.0.1", 11434, timeout=60)
    method, endpoint, encoded, _ = connection.request.call_args.args
    payload = json.loads(encoded)
    assert (method, endpoint) == ("POST", "/api/chat")
    assert payload["model"] == settings.llm_model
    assert payload["format"] == Plan.model_json_schema()
    assert payload["think"] is payload["stream"] is False
    assert plan.tasks[0].worker == "legal"
    assert settings.local_model_editions == {"demo-legal"}
    assert not settings.model_copy(update={"llm_provider": "gemini"}).local_model_editions
    connection.close.assert_called_once()


def test_ollama_rejects_a_non_loopback_endpoint():
    with pytest.raises(ValidationError, match="loopback HTTP origin"):
        Settings(_env_file=None, ollama_url="https://example.org")


def test_model_judge_reviews_current_findings_and_their_cited_passages(monkeypatch):
    settings = Settings(_env_file=None, llm_provider="ollama", llm_model="qwen3.5:9b-q4_K_M")
    reasoner = create_reasoner(settings)
    call = Mock(return_value=Review(decisions=[]))
    monkeypatch.setattr(reasoner, "_call", call)
    reasoner.judge("Find the source", [{"task_id": "T1", "query": "Find the rule", "feedback": "Old rejection",
                                        "findings": [{"text": "New finding", "citations": ["cited"]}],
                                        "passages": {"cited": "Evidence", "other": "Uncited text"}}])
    schema, _, payload = call.call_args.args
    assert schema is Review
    assert payload["tasks"] == [{"task_id": "T1", "query": "Find the rule",
                                 "findings": [{"text": "New finding", "citations": ["cited"]}],
                                 "passages": {"cited": "Evidence"}}]
