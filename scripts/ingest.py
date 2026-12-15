import argparse
import json
from pathlib import Path

from src.config import Settings
from src.ingestion.registry import read_manifest
from src.retrieval.models import encoder_for
from src.runtime import open_index


def main():
    parser = argparse.ArgumentParser(description="Build and publish a reviewed-source snapshot")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--source-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--strategy", choices=["legal", "recursive", "fixed"], default="legal")
    parser.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    sources = read_manifest(args.manifest)
    if args.fixture and any(not source.demo_only for source in sources):
        parser.error("--fixture requires a synthetic manifest")
    encoder = encoder_for("fixture" if args.fixture else settings.embedding_model)
    index = open_index(settings)
    try:
        snapshot = index.build(sources, args.source_root, encoder, strategy=args.strategy)
        print(json.dumps({"snapshot": snapshot.id, "model": snapshot.model, "editions": list(snapshot.sources),
                          "passages": len(snapshot.passages), "warnings": snapshot.warnings}, indent=2))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()
