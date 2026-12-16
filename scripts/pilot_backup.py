import argparse
from contextlib import closing
from pathlib import Path
import re
from shutil import copyfile, copytree
import sqlite3
from urllib.parse import quote, urlparse

import httpx

from src.config import Settings
from src.retrieval.index import Snapshot


def copy_database(source, destination):
    with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)


def active_snapshot_id(directory):
    with closing(sqlite3.connect(f"{(directory / 'catalog.sqlite3').resolve().as_uri()}?mode=ro", uri=True)) as db:
        row = db.execute("SELECT snapshot FROM active WHERE slot = 1").fetchone()
    if not row or re.fullmatch(r"[0-9a-f]{24}", row[0]) is None:
        raise ValueError("The catalogue has no valid active snapshot.")
    return row[0]


def check_collection(client, snapshot):
    response = client.post(f"/collections/{snapshot.collection}/points/count", json={"exact": True})
    response.raise_for_status()
    if response.json()["result"]["count"] != len(snapshot.passages):
        raise ValueError("The Qdrant collection and passage catalogue have different point counts.")


def save(client, data_dir, archive):
    if any(archive.resolve().is_relative_to((data_dir / directory).resolve())
           for directory in ("fixtures", "uploads")):
        raise ValueError("Choose a backup directory outside the PDF directories.")
    archive.mkdir(parents=True)
    copy_database(data_dir / "catalog.sqlite3", archive / "catalog.sqlite3")
    identifier = active_snapshot_id(archive)
    copyfile(data_dir / f"{identifier}.json", archive / "snapshot.json")
    snapshot = Snapshot.load(archive / "snapshot.json")
    if snapshot.id != identifier:
        raise ValueError("The snapshot does not match the catalogue.")
    check_collection(client, snapshot)
    if (data_dir / "runs.sqlite3").is_file():
        copy_database(data_dir / "runs.sqlite3", archive / "runs.sqlite3")
    if (data_dir / "fixtures").is_dir():
        copytree(data_dir / "fixtures", archive / "fixtures")
    for source in snapshot.sources.values():
        if source.edition.startswith("upload-"):
            (archive / "uploads").mkdir(exist_ok=True)
            copyfile(data_dir / "uploads" / source.file.name, archive / "uploads" / source.file.name)

    route = f"/collections/{snapshot.collection}/snapshots"
    response = client.post(route)
    response.raise_for_status()
    name = quote(response.json()["result"]["name"], safe="")
    path = archive / "vectors.snapshot"
    try:
        with client.stream("GET", f"{route}/{name}") as download:
            download.raise_for_status()
            with path.with_suffix(".tmp").open("wb") as out:
                for chunk in download.iter_bytes():
                    out.write(chunk)
        path.with_suffix(".tmp").rename(path)
    finally:
        cleanup = client.delete(f"{route}/{name}")
        cleanup.raise_for_status()
    return snapshot.id


def restore(client, data_dir, archive):
    identifier = active_snapshot_id(archive)
    snapshot = Snapshot.load(archive / "snapshot.json")
    if snapshot.id != identifier:
        raise ValueError("The snapshot does not match the catalogue.")
    route = f"/collections/{snapshot.collection}"
    response = client.get(f"{route}/exists")
    response.raise_for_status()
    if response.json()["result"]["exists"]:
        raise ValueError("The target Qdrant collection already exists. Use a separate Qdrant instance.")
    with (archive / "vectors.snapshot").open("rb") as vectors:
        data_dir.mkdir(parents=True)
        destination = data_dir / f"{identifier}.json"
        copyfile(archive / "snapshot.json", destination)
        if (archive / "runs.sqlite3").is_file():
            copyfile(archive / "runs.sqlite3", data_dir / "runs.sqlite3")
        if (archive / "fixtures").is_dir():
            copytree(archive / "fixtures", data_dir / "fixtures")
        if (archive / "uploads").is_dir():
            copytree(archive / "uploads", data_dir / "uploads")
        upload = client.post(f"{route}/snapshots/upload", params={"priority": "snapshot"},
                             files={"snapshot": ("vectors.snapshot", vectors, "application/octet-stream")})
        upload.raise_for_status()
    check_collection(client, snapshot)
    catalogue = data_dir / "catalog.sqlite3"
    temporary = catalogue.with_suffix(".tmp")
    copyfile(archive / "catalog.sqlite3", temporary)
    temporary.replace(catalogue)
    return snapshot.id


def main():
    parser = argparse.ArgumentParser(description="Back up or restore the active local pilot snapshot and saved reports")
    parser.add_argument("action", choices=("save", "restore"))
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    settings = Settings()
    origin = urlparse(settings.qdrant_url)
    if (origin.scheme != "http" or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
            or origin.username or origin.password or origin.query or origin.fragment or origin.path not in {"", "/"}):
        parser.error("Set QDRANT_URL to the local Qdrant server's HTTP origin.")
    action = save if args.action == "save" else restore
    try:
        with httpx.Client(base_url=settings.qdrant_url, timeout=120, trust_env=False) as client:
            identifier = action(client, settings.data_dir, args.archive)
    except (OSError, ValueError, sqlite3.Error, httpx.HTTPError) as error:
        parser.exit(1, f"{error}\n")
    print(f"{args.action.capitalize()} complete for snapshot {identifier}.")


if __name__ == "__main__":
    main()
