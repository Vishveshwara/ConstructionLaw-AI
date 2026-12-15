from hashlib import sha256
import json
from pathlib import Path

from src.schemas import Source


def read_manifest(path: Path) -> list[Source]:
    sources = [Source.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8"))]
    if len({source.edition for source in sources}) != len(sources):
        raise ValueError("Each source edition must appear once")
    return sources


def verify_file(source: Source, root: Path) -> tuple[Path, str]:
    path = (root / source.file).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"{source.edition} must be inside the input directory")
    with path.open("rb") as file:
        if file.read(5) != b"%PDF-":
            raise ValueError(f"{source.edition} did not contain PDF data")
        file.seek(0)
        digest = sha256()
        while block := file.read(1024 * 1024):
            digest.update(block)
    actual = digest.hexdigest()
    if not source.sha256 or source.sha256 != actual:
        raise ValueError(f"Missing or mismatched SHA-256 for {source.edition}. File SHA-256 is {actual}")
    return path, actual
