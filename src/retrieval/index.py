from collections import defaultdict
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


def _snapshot_id(sources: list[Source], model: str, strategy: str) -> str:
    metadata = [source.model_dump(mode="json", exclude={"pdf_pages"} if source.pdf_pages is None else None)
                for source in sorted(sources, key=lambda item: item.edition)]
    signature = json.dumps(["snapshot-v5", model, strategy, metadata], sort_keys=True)
    return sha256(signature.encode()).hexdigest()[:24]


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

    def build(self, sources: list[Source], source_root: Path, encoder, strategy: str = "legal",
              *, append: bool = False) -> Snapshot:
        checked = [(s, *verify_file(s, source_root)) for s in sources
                   if s.allow_index and s.review_status not in {"disputed", "withdrawn"}]
        if not checked:
            raise ValueError("No indexable source versions in the manifest")
        approved = {s.edition: s for s, _, _ in checked}
        # Serializes publishers. Readers keep using the last committed snapshot.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT snapshot FROM active WHERE slot = 1").fetchone()
            previous_path = self.root / f"{current[0]}.json" if current else None
            previous = Snapshot.load(previous_path) if previous_path and previous_path.is_file() else None
            if append and previous:
                strategy = next((candidate for candidate in ("legal", "recursive", "fixed")
                                 if previous.id == _snapshot_id(list(previous.sources.values()),
                                                                encoder.identity, candidate)), strategy)
            compatible = previous is not None and (
                previous.id == _snapshot_id(list(previous.sources.values()), encoder.identity, strategy)
            )
            if append and current:
                if not compatible or not self.client.collection_exists(previous.collection):
                    raise ValueError("The active index must be available and use the same embedding and chunking settings.")
                approved = previous.sources | approved
            elif previous is not None:
                for source in previous.sources.values():
                    if source.edition.startswith("upload-") and source.edition not in approved:
                        approved[source.edition] = source
                        checked.append((source, *verify_file(source, self.root / "uploads")))
            snapshot_id = _snapshot_id(list(approved.values()), encoder.identity, strategy)
            path = self.root / f"{snapshot_id}.json"
            collection = f"construction_{snapshot_id}"
            if path.exists() and self.client.collection_exists(collection):
                snapshot = Snapshot.load(path)
                if set(snapshot.passages) == self._vector_ids(collection):
                    db.execute("INSERT OR REPLACE INTO active VALUES (1, ?)", (snapshot_id,))
                    return snapshot
            if current and current[0] == snapshot_id:
                raise RuntimeError("Active snapshot is inconsistent. Restore its vector store or build a new snapshot.")
            passages = {}
            warnings = []
            existing = None
            reusable = defaultdict(list)
            reused_warnings = defaultdict(list)
            if compatible and self.client.collection_exists(previous.collection):
                existing = previous
                for passage in previous.passages.values():
                    if previous.sources[passage.edition] == approved.get(passage.edition):
                        reusable[passage.edition].append(passage)
                for warning in previous.warnings:
                    reused_warnings[warning.partition(":")[0]].append(warning)
            if append:
                for edition, chunks in reusable.items():
                    passages.update((passage.id, passage) for passage in chunks)
                if previous:
                    warnings.extend(previous.warnings)
            for source, file, digest in checked:
                if source.edition in reusable:
                    if not append:
                        passages.update((passage.id, passage) for passage in reusable[source.edition])
                        warnings.extend(reused_warnings[source.edition])
                    continue
                pages, issues = parse_pdf(file, source.pdf_pages, layout=source.layout)
                warnings.extend(f"{source.edition}: {issue}" for issue in issues)
                chunks = chunk_pages(source, digest, pages, encoder.count, strategy)
                if append and not chunks:
                    raise ValueError("No searchable text found. Upload a PDF with text or a reviewed OCR text layer.")
                passages.update((passage.id, passage) for passage in chunks)
            if not passages:
                raise ValueError("No text could be indexed. " + " ".join(warnings))
            snapshot = Snapshot(snapshot_id, encoder.identity, approved, passages, warnings)
            if self.client.collection_exists(collection):
                self.client.delete_collection(collection)
            self.client.create_collection(collection, vectors_config=models.VectorParams(
                size=encoder.dimensions, distance=models.Distance.COSINE
            ))
            iterator = iter(passages.values())
            while batch := list(islice(iterator, 64)):
                vectors = {}
                reused_ids = [passage.id for passage in batch if passage.edition in reusable]
                if existing is not None and reused_ids:
                    points = self.client.retrieve(existing.collection, ids=reused_ids,
                                                  with_payload=False, with_vectors=True)
                    vectors.update({str(point.id): point.vector for point in points
                                    if isinstance(point.vector, list) and len(point.vector) == encoder.dimensions})
                missing = [passage for passage in batch if passage.id not in vectors]
                if missing:
                    embeddings = encoder.encode([passage.search_text for passage in missing])
                    vectors.update((passage.id, vector) for passage, vector in zip(missing, embeddings, strict=True))
                self.client.upsert(collection, points=[
                    models.PointStruct(id=p.id, vector=vectors[p.id], payload={"edition": p.edition})
                    for p in batch
                ], wait=True)
            if self._vector_ids(collection) != set(passages):
                raise RuntimeError("Vector and evidence IDs do not match")
            snapshot.dump(path)
            db.execute("INSERT OR REPLACE INTO active VALUES (1, ?)", (snapshot_id,))
            return snapshot
