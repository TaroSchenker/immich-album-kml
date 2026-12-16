# immich-album-kml

Zero-dependency Python CLI and library that exports GPS-tagged photo coordinates, capture timestamps, captions, camera metadata, and optional chronological route tracks from an [Immich](https://immich.app/) album into standards-compliant **KML 2.2** (`.kml`) or **KMZ** (`.kmz`).

- **Read-only Immich API only:** Talks solely to `GET /api/albums/{id}` using your own scoped read-only API key (`x-api-key`). Zero direct Postgres access, zero write/delete calls.
- **Offline fixture mode:** Can also convert a pre-exported Immich album JSON file (`--input album.json`) completely offline.
- **Open exported files locally:** Inspect the resulting `.kml` or `.kmz` files in desktop GIS software, Google Earth, or locally in your browser with [kmlviewer.app](https://kmlviewer.app/) (its built-in Outline map works offline once loaded without uploading your file; optional street/satellite basemaps fetch map tiles for the visible area).

## Installation

Requires Python 3.9+ (standard library only, no third-party packages).

```bash
pip install .
```

## CLI Usage

### Export directly from an Immich server

```bash
export IMMICH_URL="https://photos.example.com"
export IMMICH_API_KEY="your-scoped-read-only-api-key"

# Export to KML 2.2 with a chronological LineString route track
immich-album-kml --album-id 9a8b7c6d-1234-4567-89ab-cdef01234567 -o trip.kml

# Export to compressed KMZ grouped into YYYY-MM-DD folders
immich-album-kml --album-id 9a8b7c6d-1234-4567-89ab-cdef01234567 --group-by-day -o trip.kmz
```

### Export offline from an Immich album JSON file

```bash
immich-album-kml --input tests/fixtures/sample_album.json --group-by-day -o sample.kml
immich-album-kml --input tests/fixtures/sample_album.json --no-track -o sample.kmz
```

## Security & Privacy Notes

- Validates `IMMICH_URL` strictly to `http://` or `https://` with no embedded credentials.
- Validates `--album-id` against `[A-Za-z0-9_-]{1,128}` to prevent path traversal.
- Strips illegal XML 1.0 control characters and escapes all album/caption/EXIF text via `xml.etree.ElementTree`.
- Never writes `IMMICH_API_KEY` into output files, stdout, or error messages.
- Caps HTTP album responses at 50 MiB and enforces a socket timeout (default 30s).

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](LICENSE).
