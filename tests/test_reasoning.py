from io import BytesIO
import json
from unittest.mock import Mock

from pydantic import ValidationError
import pytest

from src.agents.contracts import ClaimAssessment, Plan, Review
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

    client.assert_called_once_with("127.0.0.1", 11434, timeout=None)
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


@pytest.mark.parametrize(("provider", "model", "host", "path", "token_limit"), [
    ("openrouter", "google/gemma-4-26b-a4b-it:free", "openrouter.ai", "/api/v1/chat/completions", "max_tokens"),
    ("groq", "qwen/qwen3.8-27b", "api.groq.com", "/openai/v1/chat/completions", "max_completion_tokens"),
])
def test_hosted_provider_validates_structured_chat(monkeypatch, provider, model, host, path, token_limit):
    settings = Settings(_env_file=None, llm_provider=provider, llm_model=model,
                        openrouter_api_key="openrouter-test", groq_api_key="groq-test",
                        ollama_source_editions={"local-only"}, cloud_source_editions={"public-edition"})
    content = json.dumps({"tasks": [{"worker": "legal", "query": "Find RERA Section 13"}]})
    response = BytesIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": content}}]}).encode())
    response.status = 200
    connection = Mock()
    connection.getresponse.return_value = response
    client = Mock(return_value=connection)
    monkeypatch.setattr("src.agents.reasoning.HTTPSConnection", client)

    plan = create_reasoner(settings).plan("What does the RERA Act say?", Scope(state="IN-TN"))

    assert plan.tasks[0].worker == "legal"
    assert settings.configured_model_editions == {"public-edition"}
    assert settings.model_copy(update={"llm_provider": "ollama"}).configured_model_editions == {"local-only"}
    client.assert_called_once_with(host, timeout=None)
    method, endpoint, encoded, headers = connection.request.call_args.args
    payload = json.loads(encoded)
    assert (method, endpoint) == ("POST", path)
    assert headers["Authorization"] == f"Bearer {provider}-test"
    assert payload["model"] == model
    assert payload["response_format"] == {"type": "json_object"}
    assert payload[token_limit] == 4096
    assert payload.get("reasoning_effort") == ("none" if provider == "groq" else None)
    connection.close.assert_called_once()


@pytest.mark.parametrize(("status", "choice", "error"), [
    (429, {}, "openrouter returned HTTP 429"),
    (200, {"finish_reason": "stop", "message": {"content": '{"tasks":"wrong type"}'}},
     "schema validation"),
    (200, {"finish_reason": "stop", "message": {"content": '{"tasks":['}}, "invalid JSON"),
    (200, {"finish_reason": "length", "message": {"content": '{"tasks":['}}, "length, partial content"),
    (200, {"finish_reason": "length", "message": {"content": None}}, "length, empty content"),
    (200, {"finish_reason": "stop", "message": {"content": " "}}, "empty structured response content"),
])
def test_hosted_provider_rejects_failed_responses(monkeypatch, status, choice, error):
    settings = Settings(_env_file=None, llm_provider="openrouter", llm_model="example-model",
                        openrouter_api_key="openrouter-test")
    response = BytesIO(json.dumps({"choices": [choice]}).encode())
    response.status = status
    connection = Mock()
    connection.getresponse.return_value = response
    monkeypatch.setattr("src.agents.reasoning.HTTPSConnection", Mock(return_value=connection))

    with pytest.raises(RuntimeError, match=error):
        create_reasoner(settings).plan("Find the rule", Scope(state="IN-TN"))

    connection.close.assert_called_once()


def test_hosted_provider_requires_its_own_api_key():
    settings = Settings(_env_file=None, llm_provider="groq", llm_model="qwen/qwen3.8-27b",
                        openrouter_api_key="openrouter-test", groq_api_key="")
    assert not settings.generation_configured
    with pytest.raises(ValueError, match="Configure LLM_MODEL"):
        create_reasoner(settings)


def test_model_judge_reviews_current_findings_and_their_cited_passages(monkeypatch):
    settings = Settings(_env_file=None, llm_provider="ollama", llm_model="qwen3.5:9b-q4_K_M")
    reasoner = create_reasoner(settings)
    call = Mock(return_value=Review(decisions=[]))
    monkeypatch.setattr(reasoner, "_call", call)
    reasoner.judge("Find the source", [{"task_id": "T1", "query": "Find the rule", "feedback": "Old rejection",
                                        "findings": [{"claim_id": "T1.2.1", "text": "New finding", "citations": ["cited"]}],
                                        "passages": {"cited": "Evidence", "other": "Uncited text"}}])
    schema, _, payload = call.call_args.args
    assert schema is Review
    assert payload["tasks"] == [{"task_id": "T1", "query": "Find the rule",
                                 "findings": [{"claim_id": "T1.2.1", "text": "New finding", "citations": ["cited"]}],
                                 "passages": {"cited": "Evidence"}}]


def test_claim_assessment_requires_boolean_flags():
    with pytest.raises(ValidationError, match="evidence_supported"):
        ClaimAssessment.model_validate({"claim_id": "T1.1.1", "evidence_supported": "true",
                                        "relevant_to_question": True, "reason": "A string is an invalid flag"})
