from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import sqlite3

from qdrant_client import QdrantClient, models

from src.ingestion.legal_chunker import chunk_pages
from src.ingestion.pdf_parser import parse_pdf
from src.ingestion.registry import verify_file
from src.schemas import Passage, Source


@dataclass
class Snapshot:
    id: str
    model: str
    sources: dict[str, Source]
    passages: dict[str, Passage]
    warnings: list[str]

    @property
    def collection(self) -> str:
        return f"construction_{self.id}"

    def dump(self, path: Path):
        record = {
            "id": self.id, "model": self.model, "warnings": self.warnings,
            "sources": [source.model_dump(mode="json") for source in self.sources.values()],
            "passages": [passage.model_dump(mode="json") for passage in self.passages.values()],
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)

    @classmethod
    def load(cls, path: Path):
        record = json.loads(path.read_text(encoding="utf-8"))
        sources = [Source.model_validate(item) for item in record["sources"]]
        passages = [Passage.model_validate(item) for item in record["passages"]]
        return cls(record["id"], record["model"], {s.edition: s for s in sources},
                   {p.id: p for p in passages}, record["warnings"])


class Index:
    def __init__(self, root: Path, client: QdrantClient):
        self.root = root
        self.client = client
        root.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS active (slot INTEGER PRIMARY KEY CHECK(slot = 1), snapshot TEXT)")
            db.commit()

    def connect(self):
        return sqlite3.connect(self.root / "catalog.sqlite3", timeout=60)

    def active(self) -> Snapshot:
        with closing(self.connect()) as db:
            row = db.execute("SELECT snapshot FROM active WHERE slot = 1").fetchone()
        if row is None:
            raise LookupError("No published snapshot. Run ingestion first.")
        return Snapshot.load(self.root / f"{row[0]}.json")

    def _vector_ids(self, collection: str) -> set[str]:
        ids = set()
        cursor = None
        while True:
            page, cursor = self.client.scroll(collection, offset=cursor, limit=256, with_payload=False)
            ids.update(str(point.id) for point in page)
            if cursor is None:
                return ids

    def build(self, sources: list[Source], source_root: Path, encoder, strategy: str = "legal") -> Snapshot:
        checked = [(s, *verify_file(s, source_root)) for s in sources
                   if s.allow_index and s.review_status not in {"disputed", "withdrawn"}]
        if not checked:
            raise ValueError("No indexable source versions in the manifest")
        metadata = [s.model_dump(mode="json") for s, _, _ in sorted(checked, key=lambda item: item[0].edition)]
        signature = json.dumps(["snapshot-v3", encoder.identity, strategy, metadata], sort_keys=True)
        snapshot_id = sha256(signature.encode()).hexdigest()[:24]
        path = self.root / f"{snapshot_id}.json"
        collection = f"construction_{snapshot_id}"
        # Serializes publishers. Readers keep using the last committed snapshot.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if path.exists() and self.client.collection_exists(collection):
                snapshot = Snapshot.load(path)
                if set(snapshot.passages) == self._vector_ids(collection):
                    db.execute("INSERT OR REPLACE INTO active VALUES (1, ?)", (snapshot_id,))
                    return snapshot
            current = db.execute("SELECT snapshot FROM active WHERE slot = 1").fetchone()
            if current and current[0] == snapshot_id:
                raise RuntimeError("Active snapshot is inconsistent. Restore its vector store or build a new snapshot.")
            passages = {}
            warnings = []
            for source, file, digest in checked:
                pages, issues = parse_pdf(file)
                warnings.extend(f"{source.edition}: {issue}" for issue in issues)
                for passage in chunk_pages(source, digest, pages, encoder.count, strategy):
                    passages[passage.id] = passage
            if not passages:
                raise ValueError("No text could be indexed. " + " ".join(warnings))
            snapshot = Snapshot(snapshot_id, encoder.identity, {s.edition: s for s, _, _ in checked},
                                passages, warnings)
            if self.client.collection_exists(collection):
                self.client.delete_collection(collection)
            self.client.create_collection(collection, vectors_config=models.VectorParams(
                size=encoder.dimensions, distance=models.Distance.COSINE
            ))
            iterator = iter(passages.values())
            while batch := list(islice(iterator, 64)):
                vectors = encoder.encode([passage.search_text for passage in batch])
                self.client.upsert(collection, points=[
                    models.PointStruct(id=p.id, vector=v, payload={"edition": p.edition})
                    for p, v in zip(batch, vectors, strict=True)
                ], wait=True)
            if self._vector_ids(collection) != set(passages):
                raise RuntimeError("Vector and evidence IDs do not match")
            snapshot.dump(path)
            db.execute("INSERT OR REPLACE INTO active VALUES (1, ?)", (snapshot_id,))
            return snapshot
