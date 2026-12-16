"""Build checksum-verified Popbuster library update packages."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import shutil

import yaml

from popbuster.delivery import MANIFEST_FILENAME, PACKAGE_FORMAT, sha256_file


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    args = parse_args()
    output = args.output.expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"Package output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)

    paths = catalog_paths()
    if args.all_media:
        paths.extend(all_media_paths())
    else:
        for tape_id in args.tape:
            paths.extend(media_paths_for_tape(tape_id))

    paths = sorted(set(paths))
    manifest_files: list[dict[str, object]] = []
    for relative_path in paths:
        source = PROJECT_ROOT / relative_path
        if not source.is_file():
            raise SystemExit(f"Package source file is missing: {source}")
        destination = output / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        manifest_files.append(
            {
                "path": relative_path.as_posix(),
                "size": source.stat().st_size,
                "sha256": sha256_file(source),
            }
        )

    revision = args.revision or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (output / MANIFEST_FILENAME).write_text(
        json.dumps(
            {"format": PACKAGE_FORMAT, "revision": revision, "files": manifest_files},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Built Popbuster library package {revision} with {len(manifest_files)} file(s): {output}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a checksum-verified Popbuster library update package."
    )
    parser.add_argument("--output", type=Path, required=True, help="Empty package directory to create.")
    parser.add_argument("--tape", action="append", default=[], help="Tape id whose clips to include. Repeat as needed.")
    parser.add_argument("--all-media", action="store_true", help="Include every local Popbuster clip.")
    parser.add_argument("--revision", help="Optional package revision label.")
    args = parser.parse_args()
    if not args.tape and not args.all_media:
        parser.error("choose at least one --tape or --all-media")
    return args


def catalog_paths() -> list[Path]:
    return sorted(
        path.relative_to(PROJECT_ROOT)
        for path in (PROJECT_ROOT / "assets" / "library").glob("*.yml")
    )


def all_media_paths() -> list[Path]:
    return sorted(
        path.relative_to(PROJECT_ROOT)
        for path in (PROJECT_ROOT / "assets" / "videos" / "home_videos").rglob("*.mp4")
    )


def media_paths_for_tape(tape_id: str) -> list[Path]:
    videos_path = PROJECT_ROOT / "assets" / "library" / "videos.yml"
    videos = yaml.safe_load(videos_path.read_text(encoding="utf-8")).get("videos", [])
    paths: list[Path] = []
    for video in videos:
        if str(video.get("tape_id", "")) != tape_id:
            continue
        paths.append(Path("assets") / str(video["file"]))
    if not paths:
        raise SystemExit(f"No local clips are assigned to tape id: {tape_id}")
    return paths


if __name__ == "__main__":
    raise SystemExit(main())
