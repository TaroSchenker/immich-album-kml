"""Command-line interface for immich-album-kml."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

from .exporter import fetch_album_json, write_kml_or_kmz


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="immich-album-kml",
        description="Export GPS-tagged photos from an Immich album to KML 2.2 or KMZ.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--album-id",
        help="Immich album ID to fetch via GET /api/albums/{id} (requires --url/IMMICH_URL and --api-key/IMMICH_API_KEY).",
    )
    source.add_argument(
        "--input",
        dest="input_json",
        help="Offline path to an Immich album JSON file (same schema as GET /api/albums/{id}).",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("IMMICH_URL", ""),
        help="Immich server base URL (or set IMMICH_URL).",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("IMMICH_API_KEY", ""),
        help="Immich scoped read-only API key (or set IMMICH_API_KEY).",
    )
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        help="Output .kml or .kmz file path.",
    )
    parser.add_argument(
        "--format",
        choices=("kml", "kmz"),
        help="Explicit output format (defaults to file extension).",
    )
    parser.add_argument(
        "--no-track",
        action="store_true",
        help="Do not emit a chronological LineString route connecting geo-tagged photos.",
    )
    parser.add_argument(
        "--group-by-day",
        action="store_true",
        help="Group photo Placemarks into YYYY-MM-DD subfolders.",
    )
    parser.add_argument(
        "--include-null-island",
        action="store_true",
        help="Include photos with exact (0.0, 0.0) coordinates.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds (default: 30).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.input_json:
            payload = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
        else:
            payload = fetch_album_json(
                args.url,
                args.api_key,
                args.album_id,
                timeout=args.timeout,
            )

        stats = write_kml_or_kmz(
            payload,
            args.output,
            fmt=args.format,
            include_track=not args.no_track,
            group_by_day=args.group_by_day,
            include_null_island=args.include_null_island,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Exported {stats.exported_photos}/{stats.total_assets} geo-tagged photos "
        f"from {stats.album_name!r} to {args.output} "
        f"(skipped {stats.skipped_without_gps} without GPS; route track={'yes' if stats.include_track else 'no'})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
