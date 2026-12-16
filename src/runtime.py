from urllib.parse import urlparse

from qdrant_client import QdrantClient

from src.config import Settings
from src.retrieval.hybrid import Search
from src.retrieval.index import Index
from src.retrieval.models import CrossEncoderReranker, encoder_for


def _disable_request_timeout(request):
    # Qdrant uses HTTPX's default timeout when its timeout argument is None.
    request.extensions["timeout"] = dict.fromkeys(("connect", "read", "write", "pool"))


def open_index(settings: Settings) -> Index:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    if settings.qdrant_url:
        url = settings.qdrant_url
        host = urlparse(url if "://" in url else f"//{url}").hostname
        if host in {"localhost", "127.0.0.1", "::1"}:
            client = QdrantClient(url=url, event_hooks={"request": [_disable_request_timeout]})
        else:
            client = QdrantClient(url=url, timeout=30)
    else:
        client = QdrantClient(path=str(settings.data_dir / "qdrant"))
    return Index(settings.data_dir, client)


def open_search(index: Index, settings: Settings, *, fixture: bool = False, rerank: bool = True) -> Search:
    snapshot = index.active()
    encoder = encoder_for("fixture" if fixture else settings.embedding_model)
    ranker = CrossEncoderReranker(settings.reranker_model) if rerank and not fixture else None
    return Search(snapshot, index.client, encoder, ranker)
