import argparse
from hashlib import sha256
import json
from pathlib import Path

import pymupdf

from src.config import Settings
from src.retrieval.models import FixtureEncoder
from src.runtime import open_index
from src.schemas import Source


FIXTURES = {
    "building": ("Rule 4 - Written planning permission",
                 "A permit officer issues written planning permission before apartment work begins."),
    "legal": ("Rule 8 - Apartment registration",
              "The developer registers apartment projects with the fictional estates office before advertising."),
    "safety": ("Rule 12 - Fire review",
               "Residential high-rise projects submit a fire safety plan for review before opening."),
}


def fixture_sources(root: Path) -> list[Source]:
    root.mkdir(parents=True, exist_ok=True)
    sources = []
    for domain, (heading, paragraph) in FIXTURES.items():
        path = root / f"{domain}.pdf"
        with pymupdf.open() as document:
            # Fix PDF metadata/IDs so duplicate builds keep the same checksum.
            page = document.new_page()
            page.insert_textbox((60, 60, 520, 750), f"{heading}\n\n{paragraph}")
            document.save(path, no_new_id=True)
        sources.append(Source(
            edition=f"demo-{domain}", title=f"Fictional construction rules ({domain})",
            instrument="rules", authority="Fictional test authority", state="IN-TN", domain=domain,
            url=f"https://example.org/fixtures/{domain}.pdf", file=path.name,
            sha256=sha256(path.read_bytes()).hexdigest(), allow_index=True,
            allow_excerpt=True, demo_only=True,
        ))
    return sources


def main():
    parser = argparse.ArgumentParser(description="Build synthetic documents and an offline demo snapshot")
    parser.parse_args()
    settings = Settings()
    root = settings.data_dir / "fixtures"
    sources = fixture_sources(root)
    index = open_index(settings)
    try:
        snapshot = index.build(sources, root, FixtureEncoder())
        print(json.dumps({"snapshot": snapshot.id, "passages": len(snapshot.passages), "synthetic": True}))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()
