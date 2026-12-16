"""Export GPS-tagged Immich albums to standards-compliant KML 2.2 and KMZ."""

from .exporter import (
    AlbumExportStats,
    GeoPhoto,
    build_kml_bytes,
    extract_geo_photos,
    fetch_album_json,
    validate_album_id,
    validate_immich_url,
    write_kml_or_kmz,
)

__all__ = [
    "AlbumExportStats",
    "GeoPhoto",
    "build_kml_bytes",
    "extract_geo_photos",
    "fetch_album_json",
    "validate_album_id",
    "validate_immich_url",
    "write_kml_or_kmz",
]
__version__ = "1.0.0"
