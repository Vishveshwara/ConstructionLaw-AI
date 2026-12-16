from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Path
from fastapi.responses import FileResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field
from typing import Literal

from src.agents.reasoning import create_reasoner
from src.agents.workflow import build_graph, run_input
from src.config import Settings
from src.retrieval.provisions import PROVISION_ID, lookup_provision, read_provisions
from src.runtime import open_index, open_search
from src.schemas import Scope


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=1000)
    scope: Scope = Field(default_factory=Scope)


class DemoRequest(BaseModel):
    fault: Literal["none", "timeout_once", "unsupported_once", "unsupported_persistent"] = "none"


def create_app(settings: Settings | None = None):
    settings = settings or Settings()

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
            with SqliteSaver.from_conn_string(str(settings.data_dir / "runs.sqlite3")) as saver:
                app.state.saver = saver
                yield
        finally:
            index.client.close()

    app = FastAPI(title="ConstructionLaw AI", lifespan=lifespan)

    def current_search():
        if app.state.search is None:
            raise HTTPException(503, "Ingest sources and restart the API")
        return app.state.search

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        search = current_search()
        fixture = search.snapshot.model == "fixture-token-hash-v1"
        generation_enabled = fixture or settings.generation_configured
        provider = "fixture" if fixture else settings.llm_provider
        return {"snapshot": search.snapshot.id, "fixture": fixture,
                "demo_enabled": fixture and settings.allow_faults,
                "generation_enabled": generation_enabled,
                "model_provider": provider if generation_enabled else None,
                "model_name": settings.llm_model if not fixture and settings.generation_configured else None}

    @app.get("/v1/documents")
    def documents():
        search = current_search()
        return [
            s.model_dump(mode="json", exclude={"file"}) |
            {"chunks": sum(p.edition == s.edition for p in search.snapshot.passages.values())}
            for s in search.snapshot.sources.values()
        ]

    @app.post("/v1/search")
    def lookup(request: SearchRequest):
        search = current_search()
        trace = search.search(request.query, request.scope)
        identifiers = dict.fromkeys(identifier for rows in trace["rankings"].values() for identifier, _ in rows[:30])
        return trace | {"snapshot": search.snapshot.id, "citations": {key: search.citation(key) for key in identifiers}}

    @app.get("/v1/provisions")
    def provisions():
        sources = current_search().snapshot.sources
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
        search = current_search()
        fixture = search.snapshot.model == "fixture-token-hash-v1"
        try:
            reasoner = create_reasoner(settings, fixture=fixture)
        except ValueError as error:
            raise HTTPException(503, str(error)) from error
        graph = build_graph(search, reasoner, fixture=fixture, allow_faults=settings.allow_faults,
                            model_source_editions=settings.configured_model_editions,
                            checkpointer=app.state.saver)
        identifier = uuid4().hex
        result = graph.invoke(run_input(request.query, request.scope, fault),
                              {"configurable": {"thread_id": identifier}, "recursion_limit": 24})
        return {"run_id": identifier, "report": result["report"], "events": result["events"]}

    @app.post("/v1/runs")
    def research(request: SearchRequest):
        return execute(request)

    @app.get("/v1/runs/{run_id}")
    def report(run_id: str = Path(pattern=r"^[a-f0-9]{32}$")):
        saved = app.state.saver.get_tuple({"configurable": {"thread_id": run_id}})
        if saved is None:
            raise HTTPException(404, "Run not found")
        values = saved.checkpoint["channel_values"]
        return {"run_id": run_id, "report": values.get("report"), "events": values.get("events", [])}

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
