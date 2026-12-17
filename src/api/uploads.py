from hashlib import sha256
from pathlib import PureWindowsPath

from src.schemas import Source


MAX_PDF_BYTES = 20 * 1024 * 1024
UPLOAD_PREFIX = "upload-"


def upload_source(filename, digest, *, demo_only=False):
    edition = f"{UPLOAD_PREFIX}{digest}"
    return Source(
        edition=edition,
        title=PureWindowsPath(filename).name or "Uploaded PDF",
        authority="User-provided document",
        instrument="Uploaded PDF",
        state="IN",
        domain="legal",
        url=f"http://localhost/v1/uploaded-documents/{edition}",
        file=f"{edition}.pdf",
        sha256=digest,
        allow_index=True,
        allow_excerpt=True,
        demo_only=demo_only,
        reference_only=True,
    )


def index_pdf(index, search, encoder, filename, content):
    if not content.startswith(b"%PDF-"):
        raise ValueError("Choose a valid PDF.")
    digest = sha256(content).hexdigest()
    source = upload_source(filename, digest, demo_only=search is not None and search.snapshot.model == "fixture-token-hash-v1")
    edition = source.edition
    path = index.root / "uploads" / source.file
    if search and edition in search.snapshot.sources:
        return search.snapshot, edition
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)
    snapshot = index.build([source], path.parent, encoder, append=True)
    return snapshot, edition
