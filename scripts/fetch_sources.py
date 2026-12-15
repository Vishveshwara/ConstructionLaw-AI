import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import Request, urlopen

from src.ingestion.registry import read_manifest

MAX_BYTES = 50 * 1024 * 1024


def fetch(source, root: Path) -> None:
    destination = (root / source.file).resolve()
    if not destination.is_relative_to(root.resolve()):
        raise ValueError("Source path escapes the input directory")
    if destination.exists() and sha256(destination.read_bytes()).hexdigest() == source.sha256:
        print(f"Verified {source.edition}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(Request(str(source.url), headers={"User-Agent": "ConstructionLawAI/0.1"}), timeout=30) as response:
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                size = 0
                digest = sha256()
                while block := response.read(64 * 1024):
                    size += len(block)
                    if size > MAX_BYTES:
                        raise ValueError("Official download exceeds 50 MiB")
                    if size == len(block) and not block.startswith(b"%PDF-"):
                        raise ValueError("Official URL did not return PDF data")
                    digest.update(block)
                    temporary.write(block)
            if digest.hexdigest() != source.sha256:
                raise ValueError("Official download does not match the registered SHA-256")
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    print(f"Downloaded and verified {source.edition}")


def main():
    parser = argparse.ArgumentParser(description="Fetch checksummed official PDFs for local lookup")
    parser.add_argument("--manifest", type=Path, default=Path("data/manifests/pilot.json"))
    parser.add_argument("--source-root", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    failures = 0
    for source in read_manifest(args.manifest):
        if not source.allow_index or not source.sha256:
            continue
        try:
            fetch(source, args.source_root)
        except (OSError, URLError, ValueError) as error:
            failures += 1
            print(f"{source.edition}: {error}")
    if failures:
        parser.exit(1)


if __name__ == "__main__":
    main()
