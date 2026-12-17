"""In-process Streamlit deployment. Only official editions can be shared across sessions."""
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter
from uuid import uuid4

import httpx
from pydantic import SecretStr

from src.agents.reasoning import ChatCompletionsReasoner, StructuredReasoner
from src.agents.sources import HOSTED_REPORT_EDITIONS
from src.agents.workflow import build_graph, run_input
from src.api.reports import report_title
from src.api.uploads import MAX_PDF_BYTES, UPLOAD_PREFIX, upload_source
from src.ingestion.legal_chunker import chunk_pages
from src.ingestion.pdf_parser import parse_pdf
from src.retrieval.hybrid import Search
from src.retrieval.index import Snapshot
from src.retrieval.provisions import lookup_provision, read_provisions
from src.schemas import Passage, Scope, Source

# Streamlit runs visitors in separate threads. Serialize access to the PDF parser.
_pdf_lock = Lock()


def load_official(path):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        data = json.load(handle)
    sources = {s["edition"]: Source.model_validate(s) for s in data["sources"]}
    if any(s.demo_only or not s.allow_excerpt or not s.allow_index or s.edition.startswith(UPLOAD_PREFIX)
           or s.state not in {"IN", "IN-TN"} or (s.allow_model and s.edition not in HOSTED_REPORT_EDITIONS)
           for s in sources.values()):
        raise ValueError("Invalid official source bundle.")
    passages = {p["id"]: Passage.model_validate(p) for p in data["passages"]}
    if any(p.edition not in sources for p in passages.values()):
        raise ValueError("Unknown edition in source bundle.")
    return Search(Snapshot(data["id"], "bm25", sources, passages, []))


class OllamaCloudReasoner(StructuredReasoner):
    def __init__(self, model, key):
        self.model = model
        self.key = key

    def _call(self, schema, instruction, data):
        # Cloud lacks local Ollama's schema-constrained decoding. Validate every response here.
        body = {
            "model": self.model, "stream": False,
            "messages": [
                {"role": "system", "content": f"{instruction} Return only a JSON object, without Markdown, "
                 f"matching this schema: {json.dumps(schema.model_json_schema())}"},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
        }
        try:
            response = httpx.post("https://ollama.com/api/chat", json=body,
                                  headers={"Authorization": f"Bearer {self.key.get_secret_value()}"},
                                  timeout=180, trust_env=False)
            response.raise_for_status()
            result = response.json()
            if not result.get("done") or result.get("done_reason") == "length":
                raise RuntimeError("Ollama Cloud did not finish the response. Try a shorter question.")
            content = result["message"]["content"].strip()
            if content.startswith("```") and content.endswith("```"):
                content = content[3:-3].removeprefix("json").strip()
            return schema.model_validate_json(content)
        except httpx.HTTPStatusError as error:
            raise RuntimeError(f"Ollama Cloud returned HTTP {error.response.status_code}. Check the key, model and quota.") from None
        except httpx.HTTPError:
            raise RuntimeError("Could not reach Ollama Cloud. Try again later.") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RuntimeError("Ollama Cloud returned an invalid JSON response. Try a different model.") from None


def model_catalogue(provider, token):
    if provider == "ollama_cloud":
        try:
            response = httpx.get("https://ollama.com/api/tags", timeout=10, trust_env=False)
            response.raise_for_status()
            return sorted({row["name"] for row in response.json()["models"]})
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return []
    host, endpoint = ChatCompletionsReasoner.endpoints[provider]
    url = f"https://{host}{endpoint.removesuffix('/chat/completions')}/models"
    try:
        response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=8, trust_env=False)
        response.raise_for_status()
        return sorted({row["id"] for row in response.json()["data"] if row.get("active", True)
                       and (provider != "openrouter" or "response_format" in row.get("supported_parameters", []))})
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return []


class HostedWorkspace:
    def __init__(self, official):
        self.official = official
        self.uploads = {}
        self.reports = {}
        self.histories = read_provisions()

    def upload(self, filename, content):
        if not content.startswith(b"%PDF-"):
            raise ValueError("Choose a valid PDF.")
        digest = sha256(content).hexdigest()
        source = upload_source(filename, digest)
        if source.edition in self.uploads:
            return source.edition
        if sum(len(pdf) for _, pdf in self.uploads.values()) + len(content) > MAX_PDF_BYTES:
            raise ValueError("This session can hold 20 MiB of PDFs. Clear the session to start again.")
        with TemporaryDirectory() as directory:
            path = Path(directory) / source.file
            path.write_bytes(content)
            with _pdf_lock:
                pages, warnings = parse_pdf(path)
        chunks = chunk_pages(source, digest, pages, lambda text: max(len(text.split()), len(text) // 4))
        if not chunks:
            raise ValueError("No searchable text found. Upload a PDF with a text layer.")
        index = Snapshot(digest, "bm25", {source.edition: source}, {p.id: p for p in chunks}, warnings)
        self.uploads[source.edition] = Search(index), content
        return source.edition

    def documents(self):
        return [s.model_dump(mode="json", exclude={"file"}) |
                {"chunks": sum(p.edition == s.edition for p in search.snapshot.passages.values())}
                for search in [self.official, *(s for s, _ in self.uploads.values())]
                for s in search.snapshot.sources.values()]

    def search_for(self, scope):
        if scope.edition and scope.edition.startswith(UPLOAD_PREFIX):
            if scope.edition not in self.uploads:
                raise ValueError("Upload this PDF in the current session.")
            return self.uploads[scope.edition][0]
        return self.official

    def lookup(self, query, scope):
        return self.search_for(scope).lookup(query, scope)

    def generate(self, question, scope, provider, model, token, allow_upload):
        if (provider not in (*ChatCompletionsReasoner.endpoints, "ollama_cloud")
                or not model.strip() or not token.strip()):
            raise ValueError("Choose a model and enter your provider API key.")
        search = self.search_for(scope)
        approved = HOSTED_REPORT_EDITIONS
        if search is not self.official:
            if not allow_upload:
                raise ValueError("Allow sending excerpts from this PDF to your chosen provider.")
            approved = {scope.edition}
        started = perf_counter()
        key = SecretStr(token.strip())
        reasoner = (OllamaCloudReasoner(model.strip(), key) if provider == "ollama_cloud"
                    else ChatCompletionsReasoner(provider, model.strip(), key))
        graph = build_graph(search, reasoner, model_source_editions=approved)
        inputs = run_input(question, scope)
        inputs["report_details"] = {
            "title": report_title(question), "started_at": started,
            "created_at": datetime.now(timezone.utc).isoformat(), "provider": provider, "model": model,
        }
        result = graph.invoke(inputs, {"recursion_limit": 24})
        identifier = uuid4().hex
        run = {"run_id": identifier, "report": result["report"], "events": result["events"]}
        self.reports[identifier] = run
        return run

    def history(self, identifier, as_of):
        return lookup_provision(self.histories[identifier], as_of, self.official.snapshot)
