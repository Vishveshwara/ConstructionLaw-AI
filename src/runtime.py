from qdrant_client import QdrantClient

from src.config import Settings
from src.retrieval.hybrid import Search
from src.retrieval.index import Index
from src.retrieval.models import CrossEncoderReranker, encoder_for


def open_index(settings: Settings) -> Index:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    client = (QdrantClient(url=settings.qdrant_url, timeout=30) if settings.qdrant_url
              else QdrantClient(path=str(settings.data_dir / "qdrant")))
    return Index(settings.data_dir, client)


def open_search(index: Index, settings: Settings, *, fixture: bool = False, rerank: bool = True) -> Search:
    snapshot = index.active()
    encoder = encoder_for("fixture" if fixture else settings.embedding_model)
    ranker = CrossEncoderReranker(settings.reranker_model) if rerank and not fixture else None
    return Search(snapshot, index.client, encoder, ranker)
