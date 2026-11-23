from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lean_sqlite import sha256_file


def build_archives(data_dir: Path, catalog_path: Path, dist_dir: Path) -> list[Path]:
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    data_path = Path(data_dir)
    dist_path = Path(dist_dir)

    release_version = catalog["release_version"]
    packs_by_category: dict[str, list[dict]] = {}
    entries = catalog.get("packs", [])
    for entry in entries:
        file_name = entry.get("file")
        if (
            not isinstance(file_name, str)
            or not file_name
            or "/" in file_name
            or "\\" in file_name
            or Path(file_name).name != file_name
        ):
            raise ValueError(
                f"catalog file must be a plain basename: {file_name!r}"
            )
    for entry in entries:
        file_name = entry.get("file")
        if entry.get("rights_status") != "cleared":
            raise ValueError(
                "pending entry with rights_status: "
                f"{file_name} ({entry.get('rights_status')!r})"
            )
        packs_by_category.setdefault(entry["category"], []).append(entry)

    dist_path.mkdir(parents=True, exist_ok=True)

    archive_paths: list[Path] = []
    for category in sorted(packs_by_category):
        entries = sorted(
            packs_by_category[category], key=lambda entry: entry["file"]
        )
        archive_path = dist_path / f"sqlite-lean-{release_version}-{category}.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in entries:
                source_path = data_path / entry["file"]
                if not source_path.is_file():
                    raise FileNotFoundError(f"missing database file: {source_path}")
                archive.write(source_path, arcname=source_path.name)
            manifest = {
                "category": category,
                "release_version": release_version,
                "packs": entries,
            }
            archive.writestr(
                f"{category}-manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            )
        archive_paths.append(archive_path)
    return archive_paths


def write_sha256sums(files: list[Path], output_path: Path) -> None:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as sums_file:
        for file_path in files:
            sums_file.write(f"{sha256_file(file_path)}  {file_path.name}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Package sqlite-lean category archives."
    )
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--dist", required=True, type=Path)
    arguments = parser.parse_args(argv)

    archive_paths = build_archives(arguments.data, arguments.catalog, arguments.dist)
    write_sha256sums(archive_paths, arguments.dist / "SHA256SUMS.txt")
    print(f"OK: {len(archive_paths)} archives written to {arguments.dist}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
