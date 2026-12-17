"""Export the approved official source text for a private Streamlit deployment."""
import gzip
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.pilot_backup import active_snapshot_id
from src.config import Settings
from src.ingestion.registry import read_manifest
from src.retrieval.index import Snapshot


def export(snapshot, manifest, output):
    approved = {s.edition: s for s in manifest if s.allow_index and s.allow_excerpt and not s.demo_only
                and not s.edition.startswith("upload-") and s.state in {"IN", "IN-TN"}}
    sources = {key: s for key, s in approved.items() if snapshot.sources.get(key) == s}
    if not sources:
        raise ValueError("Ingest the pilot manifest before preparing the hosted corpus.")
    record = {"id": snapshot.id, "sources": [s.model_dump(mode="json") for s in sources.values()],
              "passages": [p.model_dump() for p in snapshot.passages.values() if p.edition in sources]}
    temporary = output.with_suffix(".tmp")
    temporary.write_bytes(gzip.compress(json.dumps(record, ensure_ascii=False).encode(), mtime=0))
    temporary.replace(output)
    print(f"Exported {len(sources)} official editions and {len(record['passages'])} passages to {output}")


def package(output):
    """Only ship runtime code and explicitly selected data. Never copy the working tree."""
    files = [
        ".streamlit/config.toml", "LICENSE", "app/cloud.py", "app/streamlit_app.py",
        "app/design.py", "app/benchmarks.py", "app/style.css", "app/requirements.txt",
        "app/corpus.json.gz", "data/manifests/provisions.json", "data/evaluation/benchmark.json",
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as bundle:
        for path in [*map(Path, files), *sorted(Path("src").rglob("*.py"))]:
            bundle.write(path, path.as_posix())
    print(f"Prepared private Streamlit deployment at {output}")


if __name__ == "__main__":
    directory = Settings().data_dir
    snapshot = Snapshot.load(directory / f"{active_snapshot_id(directory)}.json")
    export(snapshot, read_manifest(Path("data/manifests/pilot.json")), Path("app/corpus.json.gz"))
    package(Path("results/constructionlaw-streamlit.zip"))
