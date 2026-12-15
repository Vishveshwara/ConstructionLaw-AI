from hashlib import blake2b
from pathlib import Path
import re
from threading import Lock

TOKENS = re.compile(r"\d+(?:\.\d+)?(?:\([a-z0-9]+\))*|[^\W\d_]+", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return TOKENS.findall(text.casefold())


class FixtureEncoder:
    """Deterministic vectors for synthetic fixtures and offline tests."""

    identity = "fixture-token-hash-v1"
    dimensions = 256

    def count(self, text: str) -> int:
        return max(len(tokenize(text)), (len(text) + 7) // 8)

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in tokenize(text):
                index = int.from_bytes(blake2b(token.encode(), digest_size=4).digest(), "big")
                vector[index % self.dimensions] += 1.0
            vectors.append(vector)
        return vectors


class SentenceEncoder:
    def __init__(self, model: str):
        from huggingface_hub import hf_hub_download
        from sentence_transformers import SentenceTransformer
        import torch

        torch.set_num_threads(min(torch.get_num_threads(), 4))
        revision = Path(hf_hub_download(model, "config.json")).parent.name
        self.model = SentenceTransformer(model, device="cpu", revision=revision)
        self.lock = Lock()
        self.dimensions = self.model.get_embedding_dimension()
        self.identity = f"{model}@{revision}"
        self.query_prefix = "Represent this sentence for searching relevant passages: " if "bge-small" in model or "bge-base" in model else ""

    def count(self, text: str) -> int:
        return len(self.model.tokenizer.encode(text, add_special_tokens=False, verbose=False))

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        if query and self.query_prefix:
            texts = [self.query_prefix + text for text in texts]
        with self.lock:
            return self.model.encode(texts, normalize_embeddings=True, batch_size=16).tolist()


class CrossEncoderReranker:
    def __init__(self, model: str):
        from huggingface_hub import hf_hub_download
        from sentence_transformers import CrossEncoder

        revision = Path(hf_hub_download(model, "config.json")).parent.name
        self.identity = f"{model}@{revision}"
        self.model = CrossEncoder(model, max_length=512, device="cpu", revision=revision)
        self.lock = Lock()

    def score(self, query: str, passages: list[str]) -> list[float]:
        with self.lock:
            return self.model.predict([(query, text) for text in passages], batch_size=8).tolist()

    def truncated_pairs(self, query: str, passages: list[str]) -> int:
        with self.lock:
            lengths = self.model.tokenizer(
                [query] * len(passages), text_pair=passages, return_length=True,
                truncation=False, verbose=False,
            )["length"]
        return sum(length > self.model.max_length for length in lengths)


def encoder_for(model: str):
    return FixtureEncoder() if model == "fixture" else SentenceEncoder(model)
