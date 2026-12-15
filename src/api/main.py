from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Path
from fastapi.responses import FileResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field
from typing import Literal

from src.agents.reasoning import FixtureReasoner, GeminiReasoner
from src.agents.workflow import build_graph, run_input
from src.config import Settings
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
        return {"snapshot": search.snapshot.id, "fixture": fixture,
                "demo_enabled": fixture and settings.allow_faults,
                "generation_enabled": fixture or bool(settings.llm_model and settings.google_api_key)}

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
        if fixture:
            reasoner = FixtureReasoner()
        elif settings.llm_model and settings.google_api_key:
            reasoner = GeminiReasoner(settings.llm_model, settings.google_api_key.get_secret_value())
        else:
            raise HTTPException(503, "Configure a model provider or run the synthetic fixture")
        graph = build_graph(search, reasoner, fixture=fixture, allow_faults=settings.allow_faults,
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
