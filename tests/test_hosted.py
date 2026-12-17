from pathlib import Path

import pymupdf
import httpx
import pytest

from src.agents.contracts import Plan
from src.agents.reasoning import ChatCompletionsReasoner, FixtureReasoner
from src.agents.sources import BUILDING, CENTRAL, PLANNING, STATE
from src.hosted import HostedWorkspace, OllamaCloudReasoner, model_catalogue
from pydantic import SecretStr
from src.ingestion.registry import read_manifest
from src.retrieval.hybrid import Search
from src.retrieval.index import Snapshot
from src.schemas import Passage, Scope, Span


def library():
    sources = {s.edition: s for s in read_manifest(Path("data/manifests/pilot.json"))
               if s.edition in {CENTRAL, STATE, BUILDING, PLANNING}}
    passages = {}
    for edition in (CENTRAL, BUILDING, PLANNING, STATE):
        for provision in ("Rule 14", "Rule 37", "Section 57"):
            key = edition + provision
            passages[key] = Passage(id=key, edition=edition, provision=provision,
                                    spans=[Span(pdf_page=1, start=0, end=6, text="Permit")])
    return Search(Snapshot("test", "bm25", sources, passages, []))


@pytest.mark.parametrize("question,edition", [
    ("Rule 14 of the original Tamil Nadu building rules", BUILDING),
    ("Section 57 of the Planning Act", PLANNING),
    ("Rule 37 of the Tamil Nadu RERA rules", STATE),
])
def test_numbered_search_respects_named_instrument(question, edition):
    result = library().lookup(question, Scope(state="IN-TN"))
    assert result["result"]
    assert {item["edition"] for item in result["citations"].values()} == {edition}


def test_visitor_keys_upload_consent_and_reports_are_session_scoped(monkeypatch):
    official = library()
    first, second = HostedWorkspace(official), HostedWorkspace(official)
    with pymupdf.open() as document:
        document.new_page().insert_text((60, 70), "Registration requires a written application.")
        edition = first.upload("application.pdf", document.tobytes())
    scope = Scope(edition=edition, state="IN-TN")
    assert edition not in official.snapshot.sources
    assert first.lookup("registration", scope)["result"]
    with pytest.raises(ValueError, match="current session"):
        second.lookup("registration", scope)

    credentials = []

    class VisitorModel(FixtureReasoner):
        endpoints = ChatCompletionsReasoner.endpoints

        def __init__(self, provider, model, key):
            credentials.append((provider, model, key.get_secret_value()))

    monkeypatch.setattr("src.hosted.ChatCompletionsReasoner", VisitorModel)
    args = ("What is required for registration?", scope, "groq", "selected-model")
    with pytest.raises(ValueError, match="API key"):
        first.generate(*args, "", True)
    with pytest.raises(ValueError, match="Allow sending"):
        first.generate(*args, "visitor-secret", False)
    assert not credentials
    run = first.generate(*args, "visitor-secret", True)
    assert credentials == [("groq", "selected-model", "visitor-secret")]
    assert run["report"]["findings"][0]["citations"][0]["edition"] == edition
    assert "visitor-secret" not in str(first.reports)
    assert first.reports[run["run_id"]] == run
    assert not second.reports and not second.uploads


def test_hosted_ui_switch_provider_and_clear_session(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    monkeypatch.setattr("src.hosted.load_official", lambda path: library())
    app = app_test.from_file(Path("app/cloud.py").resolve(), default_timeout=15).run()
    assert not app.exception
    app.text_input(key="visitor_key").set_value("visitor-secret").run()
    app.selectbox(key="hosted_provider").set_value("groq").run()
    assert not app.text_input(key="visitor_key").value
    app.text_input(key="visitor_key").set_value("second-secret").run()
    previous = app.session_state["workspace"]
    next(button for button in app.button if button.label == "Clear session").click().run()
    assert not app.exception
    assert not app.text_input(key="visitor_key").value
    assert app.session_state["workspace"] is not previous
    app.selectbox(key="hosted_provider").set_value("ollama_cloud").run()
    app.radio[0].set_value("Ollama setup").run()
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Local Ollama", "Ollama Cloud"]


def test_ollama_cloud_catalogue_and_schema_validation(monkeypatch):
    def get(url, **kwargs):
        assert url == "https://ollama.com/api/tags" and "headers" not in kwargs
        return httpx.Response(200, request=httpx.Request("GET", url), json={"models": [{"name": "test"}]})

    replies = iter(['{"tasks":[]}', '{"wrong":true}'])

    def post(url, **kwargs):
        assert url == "https://ollama.com/api/chat"
        assert kwargs["headers"]["Authorization"] == "Bearer visitor"
        assert kwargs["json"]["model"] == "test" and "format" not in kwargs["json"]
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"done": True, "message": {"content": next(replies)}})

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    assert model_catalogue("ollama_cloud", "visitor") == ["test"]
    model = OllamaCloudReasoner("test", SecretStr("visitor"))
    assert model._call(Plan, "Plan", {}) == Plan(tasks=[])
    with pytest.raises(RuntimeError, match="invalid JSON"):
        model._call(Plan, "Plan", {})


def test_local_ollama_stays_visible_when_offline(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    local = []

    def request(method, url, **kwargs):
        result = {"/ready": {"fixture": False, "demo_enabled": False, "model_provider": "ollama"},
                  "/v1/documents": [{"edition": BUILDING, "title": "Building rules"}],
                  "/v1/models": {"ollama": local, "groq": []}}
        return httpx.Response(200, request=httpx.Request(method, url), json=result[httpx.URL(url).path])

    monkeypatch.setattr(httpx, "request", request)
    app = app_test.from_file(Path("app/streamlit_app.py").resolve(), default_timeout=15).run()
    assert app.selectbox(key="research-provider").value == "ollama"
    assert next(b for b in app.button if b.label == "Generate report").disabled
    local.append("test:local")
    next(b for b in app.button if b.label == "Refresh models").click().run()
    assert app.selectbox(key="model-id-ollama").value == "test:local"
    assert not app.exception
