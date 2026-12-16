from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from threading import Lock
from time import perf_counter
from typing import Literal
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field
from pymupdf import FileDataError

from src.agents.reasoning import create_reasoner
from src.agents.workflow import build_graph, run_input
from src.api.reports import list_reports, report_title, saved_report
from src.api.uploads import MAX_PDF_BYTES, UPLOAD_PREFIX, index_pdf
from src.config import Settings
from src.retrieval.hybrid import Search
from src.retrieval.models import CrossEncoderReranker, encoder_for
from src.retrieval.provisions import PROVISION_ID, lookup_provision, read_provisions
from src.runtime import open_index, open_search
from src.schemas import Scope


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=1000)
    scope: Scope = Field(default_factory=Scope)


class ModelSelection(BaseModel):
    provider: Literal["ollama", "openrouter", "groq", "gemini"]
    model: str = Field(min_length=1, max_length=160)


class ResearchRequest(SearchRequest):
    model: ModelSelection | None = None
    allow_hosted_upload: bool = False


class DemoRequest(BaseModel):
    fault: Literal["none", "timeout_once", "unsupported_once", "unsupported_persistent"] = "none"


def create_app(settings: Settings | None = None):
    settings = settings or Settings()
    runs_path = settings.data_dir / "runs.sqlite3"
    upload_lock = Lock()

    def local_models():
        try:
            response = httpx.get(f"{str(settings.ollama_url).rstrip('/')}/api/tags", timeout=2, trust_env=False)
            response.raise_for_status()
            return sorted(item["name"] for item in response.json()["models"]
                          if item.get("size", 0) > 0 and item.get("name")
                          and not (item.get("remote_model") or item.get("remote_host"))
                          and not item["name"].endswith((":cloud", "-cloud")))
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return []

    @asynccontextmanager
    async def lifespan(app):
        index = open_index(settings)
        try:
            app.state.index = index
            app.state.provisions = read_provisions()
            try:
                fixture = index.active().model == "fixture-token-hash-v1"
            except LookupError:
                app.state.search = None
            else:
                app.state.search = open_search(index, settings, fixture=fixture)
            with SqliteSaver.from_conn_string(str(runs_path)) as saver:
                app.state.saver = saver
                yield
        finally:
            index.client.close()

    app = FastAPI(title="ConstructionLaw AI", lifespan=lifespan)

    def current_search():
        if app.state.search is None:
            raise HTTPException(503, "Upload a PDF or ingest sources to start searching.")
        return app.state.search

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        search = app.state.search
        fixture = search is not None and search.snapshot.model == "fixture-token-hash-v1"
        generation_enabled = fixture or settings.generation_configured
        provider = "fixture" if fixture else settings.llm_provider
        return {"snapshot": search.snapshot.id if search else None, "fixture": fixture,
                "demo_enabled": fixture and settings.allow_faults,
                "generation_enabled": generation_enabled,
                "model_provider": provider if generation_enabled else None,
                "model_name": settings.llm_model if not fixture and settings.generation_configured else None}

    @app.get("/v1/models")
    def models():
        choices = {"ollama": local_models()}
        hosted = {"openrouter": settings.openrouter_api_key, "groq": settings.groq_api_key,
                  "gemini": settings.google_api_key}
        for provider, key in hosted.items():
            if key and key.get_secret_value():
                choices[provider] = [settings.llm_model] if settings.llm_provider == provider and settings.llm_model else []
        return choices

    @app.get("/v1/models/{provider}")
    def hosted_models(provider: Literal["openrouter", "groq"]):
        endpoints = {"openrouter": ("https://openrouter.ai/api/v1/models", settings.openrouter_api_key),
                     "groq": ("https://api.groq.com/openai/v1/models", settings.groq_api_key)}
        url, key = endpoints[provider]
        if not key or not key.get_secret_value():
            return []
        try:
            response = httpx.get(url, headers={"Authorization": f"Bearer {key.get_secret_value()}"}, timeout=4)
            response.raise_for_status()
            available = response.json()["data"]
            return sorted({row["id"] for row in available if row.get("active", True)
                           and (provider != "openrouter" or "response_format" in row.get("supported_parameters", []))})
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return []

    @app.get("/v1/documents")
    def documents():
        search = app.state.search
        if search is None:
            return []
        return [
            s.model_dump(mode="json", exclude={"file"}) |
            {"chunks": sum(p.edition == s.edition for p in search.snapshot.passages.values())}
            for s in search.snapshot.sources.values()
        ]

    def publish_upload(filename, content):
        with upload_lock:
            old = app.state.search
            encoder = old.encoder if old else encoder_for(settings.embedding_model)
            reranker = old.reranker if old else CrossEncoderReranker(settings.reranker_model)
            try:
                snapshot, edition = index_pdf(app.state.index, old, encoder, filename, content)
            except (FileDataError, ValueError) as error:
                raise HTTPException(422, str(error)) from error
            app.state.search = Search(snapshot, app.state.index.client, encoder, reranker)
            return {"edition": edition, "title": snapshot.sources[edition].title,
                    "chunks": sum(p.edition == edition for p in snapshot.passages.values()),
                    "warnings": [warning for warning in snapshot.warnings if warning.startswith(f"{edition}:")]}

    @app.post("/v1/uploads")
    async def upload_pdf(request: Request, filename: str = Query(min_length=1, max_length=255)):
        url = settings.qdrant_url
        if url and urlparse(url if "://" in url else f"//{url}").hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise HTTPException(409, "PDF uploads require a local Qdrant index.")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_PDF_BYTES:
                raise HTTPException(413, "Choose a PDF no larger than 20 MiB.")
            content.extend(chunk)
        if not content.startswith(b"%PDF-"):
            raise HTTPException(422, "Choose a valid PDF.")
        return await run_in_threadpool(publish_upload, filename, content)

    @app.get("/v1/uploaded-documents/{edition}")
    def uploaded_document(edition: str = Path(pattern=r"^upload-[a-f0-9]{64}$")):
        if edition not in current_search().snapshot.sources:
            raise HTTPException(404, "Uploaded PDF not found.")
        path = settings.data_dir / "uploads" / f"{edition}.pdf"
        if not path.is_file():
            raise HTTPException(404, "Uploaded PDF file is unavailable.")
        return FileResponse(path, media_type="application/pdf")

    @app.post("/v1/search")
    def lookup(request: SearchRequest):
        search = current_search()
        trace = search.search(request.query, request.scope)
        identifiers = dict.fromkeys(identifier for rows in trace["rankings"].values() for identifier, _ in rows[:30])
        return trace | {"snapshot": search.snapshot.id, "citations": {key: search.citation(key) for key in identifiers}}

    @app.get("/v1/provisions")
    def provisions():
        search = app.state.search
        sources = search.snapshot.sources if search else {}
        return [
            {"id": history.id, "label": history.label, "state": history.state,
             "checked_through": history.checked_through}
            for history in app.state.provisions.values()
            if history.first_source.edition in sources
            and sources[history.first_source.edition].sha256 == history.first_source.sha256
        ]

    @app.get("/v1/provisions/{provision_id}")
    def provision_as_of(as_of: date, provision_id: str = Path(pattern=PROVISION_ID)):
        history = app.state.provisions.get(provision_id)
        if history is None:
            raise HTTPException(404, "Tracked provision not found")
        return lookup_provision(history, as_of, current_search().snapshot)

    @app.get("/v1/evidence/{identifier}")
    def evidence(identifier: str):
        search = current_search()
        if identifier not in search.snapshot.passages:
            raise HTTPException(404, "Evidence ID is absent from this snapshot")
        return search.citation(identifier)

    @app.get("/v1/fixture-documents/{edition}")
    def fixture_document(edition: str):
        source = current_search().snapshot.sources.get(edition)
        if source is None or not source.demo_only or not source.allow_excerpt:
            raise HTTPException(404, "Fixture edition is unavailable")
        root = (settings.data_dir / "fixtures").resolve()
        path = (root / source.file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, "Fixture PDF is unavailable")
        return FileResponse(path, media_type="application/pdf")

    def execute(request: SearchRequest, fault="none"):
        started_at = perf_counter()
        search = current_search()
        fixture = search.snapshot.model == "fixture-token-hash-v1"
        selected = request.model if isinstance(request, ResearchRequest) else None
        selected_settings = settings
        if selected and not fixture:
            selected_settings = settings.model_copy(update={"llm_provider": selected.provider,
                                                             "llm_model": selected.model.strip()})
        provider = "fixture" if fixture else selected_settings.llm_provider
        approved = set(selected_settings.configured_model_editions)
        private = {edition for edition in search.snapshot.sources if edition.startswith(UPLOAD_PREFIX)}
        approved -= private
        if selected and provider == "ollama" and selected_settings.llm_model not in local_models():
            raise HTTPException(422, "Choose an installed local Ollama model.")
        if request.scope.edition in private:
            if provider == "ollama" and not selected and selected_settings.llm_model not in local_models():
                raise HTTPException(422, "Choose an installed local Ollama model for this upload.")
            if provider not in {"fixture", "ollama"} and not (selected and request.allow_hosted_upload):
                raise HTTPException(422, "Allow sending excerpts to the selected provider for this report, or choose Ollama.")
            approved.add(request.scope.edition)
        try:
            reasoner = create_reasoner(selected_settings, fixture=fixture)
        except ValueError as error:
            raise HTTPException(503, str(error)) from error
        graph = build_graph(search, reasoner, fixture=fixture, allow_faults=settings.allow_faults,
                            model_source_editions=approved,
                            checkpointer=app.state.saver)
        identifier = uuid4().hex
        inputs = run_input(request.query, request.scope, fault)
        inputs["report_details"] = {
            "title": report_title(request.query), "started_at": started_at,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "provider": provider, "model": None if fixture else selected_settings.llm_model,
        }
        result = graph.invoke(inputs,
                              {"configurable": {"thread_id": identifier}, "recursion_limit": 24})
        return {"run_id": identifier, "report": result["report"], "events": result["events"]}

    @app.post("/v1/runs")
    def research(request: ResearchRequest):
        return execute(request)

    @app.get("/v1/runs")
    def reports():
        return list_reports(runs_path, app.state.saver)

    @app.get("/v1/runs/{run_id}")
    def report(run_id: str = Path(pattern=r"^[a-f0-9]{32}$")):
        run = saved_report(app.state.saver, run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        return run

    if settings.allow_faults:
        @app.post("/v1/demo/scenarios")
        def demo(request: DemoRequest):
            if current_search().snapshot.model != "fixture-token-hash-v1":
                raise HTTPException(409, "The fault lab requires an active synthetic snapshot")
            return execute(SearchRequest(
                query="What permits, registration, and fire safety review are needed for an apartment?",
                scope=Scope(state="IN-TN"),
            ), request.fault)

    return app


app = create_app()
