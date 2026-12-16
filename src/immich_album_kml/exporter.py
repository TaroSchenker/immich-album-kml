"""Core Immich album reader and KML 2.2 / KMZ exporter (zero third-party dependencies)."""

from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

KML_NS = "http://www.opengis.net/kml/2.2"
ET.register_namespace("", KML_NS)

_ALBUM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
# XML 1.0 forbids C0 control chars except \t (0x09), \n (0x0A), \r (0x0D).
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]")

MAX_RESPONSE_BYTES = 50 * 1024 * 1024  # 50 MiB safety cap


def _tag(name: str) -> str:
    return f"{{{KML_NS}}}{name}"


def sanitize_xml_text(value: Any) -> str:
    """Coerce value to a safe XML 1.0 string (ElementTree handles entity escaping)."""
    if value is None:
        return ""
    text = str(value)
    return _ILLEGAL_XML_RE.sub("", text)


def validate_immich_url(url: str) -> str:
    """Validate Immich base URL (must be http/https with host, no credentials or whitespace)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Immich URL must be a non-empty string.")
    cleaned = url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Immich URL must not contain whitespace.")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed.")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Immich URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Do not embed credentials in IMMICH_URL; pass IMMICH_API_KEY separately.")
    return cleaned.rstrip("/")


def validate_album_id(album_id: str) -> str:
    """Validate album ID to prevent URL path traversal or query injection."""
    if not isinstance(album_id, str) or not _ALBUM_ID_RE.fullmatch(album_id):
        raise ValueError("Invalid album ID format; expected letters, digits, hyphens, or underscores.")
    return album_id


def fetch_album_json(
    immich_url: str,
    api_key: str,
    album_id: str,
    *,
    timeout: float = 30.0,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> dict[str, Any]:
    """Fetch album metadata and assets via Immich's read-only REST API (/api/albums/{id})."""
    base = validate_immich_url(immich_url)
    safe_id = validate_album_id(album_id)
    if not api_key or not api_key.strip():
        raise ValueError("IMMICH_API_KEY is required when fetching from an Immich server.")

    endpoint = f"{base}/api/albums/{safe_id}"
    req = urllib.request.Request(
        endpoint,
        method="GET",
        headers={
            "Accept": "application/json",
            "x-api-key": api_key.strip(),
            "User-Agent": "immich-album-kml/1.0.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError(f"Album response exceeded {max_bytes} byte safety limit.")
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never echo api_key in exception messages.
        raise RuntimeError(f"Immich API returned HTTP {exc.code} for album {safe_id!r}.") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to connect to Immich server: {exc.reason}") from None


def _valid_coord(lat: Any, lon: Any, *, include_null_island: bool = False) -> Optional[tuple[float, float]]:
    if lat is None or lon is None or isinstance(lat, bool) or isinstance(lon, bool):
        return None
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None
    if not include_null_island and lat_f == 0.0 and lon_f == 0.0:
        return None
    return lat_f, lon_f


def _parse_altitude(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        alt = float(value)
    except (TypeError, ValueError):
        return None
    return alt if math.isfinite(alt) else None


@dataclass(frozen=True)
class GeoPhoto:
    asset_id: str
    name: str
    latitude: float
    longitude: float
    altitude: Optional[float]
    captured_at: Optional[str]
    caption: str
    city: str
    state: str
    country: str
    camera: str

    @property
    def day_key(self) -> str:
        if self.captured_at and len(self.captured_at) >= 10 and self.captured_at[4:5] == "-":
            return self.captured_at[:10]
        return "Undated"

    def kml_coord(self) -> str:
        if self.altitude is not None:
            return f"{self.longitude:.6f},{self.latitude:.6f},{self.altitude:.2f}"
        return f"{self.longitude:.6f},{self.latitude:.6f}"


@dataclass(frozen=True)
class AlbumExportStats:
    album_name: str
    total_assets: int
    exported_photos: int
    skipped_without_gps: int
    include_track: bool


def extract_geo_photos(
    album_payload: dict[str, Any], *, include_null_island: bool = False
) -> tuple[str, str, list[GeoPhoto], int]:
    """Extract sorted GPS-tagged photos from an Immich /api/albums/{id} JSON payload."""
    album_name = sanitize_xml_text(album_payload.get("albumName") or "Immich Album").strip() or "Immich Album"
    album_desc = sanitize_xml_text(album_payload.get("description") or "").strip()
    assets = album_payload.get("assets") or []
    if not isinstance(assets, list):
        raise ValueError("Album JSON 'assets' field must be a list.")

    photos: list[GeoPhoto] = []
    skipped = 0

    for asset in assets:
        if not isinstance(asset, dict):
            skipped += 1
            continue
        exif = asset.get("exifInfo") if isinstance(asset.get("exifInfo"), dict) else {}
        coords = _valid_coord(
            exif.get("latitude"),
            exif.get("longitude"),
            include_null_island=include_null_island,
        )
        if coords is None:
            skipped += 1
            continue

        lat_f, lon_f = coords
        alt_f = _parse_altitude(exif.get("altitude"))
        captured = (
            exif.get("dateTimeOriginal")
            or asset.get("localDateTime")
            or asset.get("fileCreatedAt")
            or None
        )
        captured_str = sanitize_xml_text(captured).strip() or None
        file_name = sanitize_xml_text(asset.get("originalFileName") or asset.get("id") or "Photo").strip()
        caption = sanitize_xml_text(exif.get("description") or asset.get("description") or "").strip()
        city = sanitize_xml_text(exif.get("city") or "").strip()
        state = sanitize_xml_text(exif.get("state") or "").strip()
        country = sanitize_xml_text(exif.get("country") or "").strip()
        make = sanitize_xml_text(exif.get("make") or "").strip()
        model = sanitize_xml_text(exif.get("model") or "").strip()
        camera = " ".join(part for part in (make, model) if part)

        photos.append(
            GeoPhoto(
                asset_id=sanitize_xml_text(asset.get("id") or ""),
                name=file_name,
                latitude=lat_f,
                longitude=lon_f,
                altitude=alt_f,
                captured_at=captured_str,
                caption=caption,
                city=city,
                state=state,
                country=country,
                camera=camera,
            )
        )

    photos.sort(key=lambda p: (p.captured_at is None, p.captured_at or "", p.name))
    return album_name, album_desc, photos, skipped


def _append_placemark(parent: ET.Element, photo: GeoPhoto) -> None:
    pm = ET.SubElement(parent, _tag("Placemark"))
    ET.SubElement(pm, _tag("name")).text = photo.name

    desc_parts = []
    if photo.caption:
        desc_parts.append(photo.caption)
    location = ", ".join(part for part in (photo.city, photo.state, photo.country) if part)
    if location:
        desc_parts.append(f"Location: {location}")
    if photo.captured_at:
        desc_parts.append(f"Captured: {photo.captured_at}")
    if photo.camera:
        desc_parts.append(f"Camera: {photo.camera}")
    if desc_parts:
        ET.SubElement(pm, _tag("description")).text = "\n".join(desc_parts)

    if photo.captured_at:
        ts = ET.SubElement(pm, _tag("TimeStamp"))
        ET.SubElement(ts, _tag("when")).text = photo.captured_at

    ET.SubElement(pm, _tag("styleUrl")).text = "#photoPin"

    ext = ET.SubElement(pm, _tag("ExtendedData"))
    for key, val in (
        ("assetId", photo.asset_id),
        ("fileName", photo.name),
        ("capturedAt", photo.captured_at or ""),
        ("city", photo.city),
        ("state", photo.state),
        ("country", photo.country),
        ("camera", photo.camera),
    ):
        if val:
            data_el = ET.SubElement(ext, _tag("Data"), {"name": key})
            ET.SubElement(data_el, _tag("value")).text = val

    pt = ET.SubElement(pm, _tag("Point"))
    ET.SubElement(pt, _tag("coordinates")).text = photo.kml_coord()


def build_kml_bytes(
    album_payload: dict[str, Any],
    *,
    include_track: bool = True,
    group_by_day: bool = False,
    include_null_island: bool = False,
) -> tuple[bytes, AlbumExportStats]:
    """Build UTF-8 KML 2.2 document bytes and export statistics from an Immich album payload."""
    album_name, album_desc, photos, skipped = extract_geo_photos(
        album_payload, include_null_island=include_null_island
    )

    kml = ET.Element(_tag("kml"))
    doc = ET.SubElement(kml, _tag("Document"))
    ET.SubElement(doc, _tag("name")).text = album_name
    if album_desc:
        ET.SubElement(doc, _tag("description")).text = album_desc

    # Photo pin style
    pin_style = ET.SubElement(doc, _tag("Style"), {"id": "photoPin"})
    icon_style = ET.SubElement(pin_style, _tag("IconStyle"))
    ET.SubElement(icon_style, _tag("scale")).text = "1.0"

    # Route track style
    track_style = ET.SubElement(doc, _tag("Style"), {"id": "albumTrack"})
    line_style = ET.SubElement(track_style, _tag("LineStyle"))
    ET.SubElement(line_style, _tag("color")).text = "ff2563eb"  # KML aabbggrr
    ET.SubElement(line_style, _tag("width")).text = "3"

    photos_folder = ET.SubElement(doc, _tag("Folder"))
    ET.SubElement(photos_folder, _tag("name")).text = "Photos"

    if group_by_day:
        by_day: dict[str, list[GeoPhoto]] = defaultdict(list)
        for photo in photos:
            by_day[photo.day_key].append(photo)
        for day, day_photos in by_day.items():
            day_folder = ET.SubElement(photos_folder, _tag("Folder"))
            ET.SubElement(day_folder, _tag("name")).text = day
            for photo in day_photos:
                _append_placemark(day_folder, photo)
    else:
        for photo in photos:
            _append_placemark(photos_folder, photo)

    emitted_track = False
    if include_track and len(photos) >= 2:
        route_folder = ET.SubElement(doc, _tag("Folder"))
        ET.SubElement(route_folder, _tag("name")).text = "Route"
        pm = ET.SubElement(route_folder, _tag("Placemark"))
        ET.SubElement(pm, _tag("name")).text = f"{album_name} Route"
        ET.SubElement(pm, _tag("styleUrl")).text = "#albumTrack"
        line = ET.SubElement(pm, _tag("LineString"))
        ET.SubElement(line, _tag("tessellate")).text = "1"
        ET.SubElement(line, _tag("coordinates")).text = " ".join(p.kml_coord() for p in photos)
        emitted_track = True

    ET.indent(kml, space="  ")
    xml_bytes = ET.tostring(kml, encoding="utf-8", xml_declaration=True) + b"\n"
    stats = AlbumExportStats(
        album_name=album_name,
        total_assets=len(photos) + skipped,
        exported_photos=len(photos),
        skipped_without_gps=skipped,
        include_track=emitted_track,
    )
    return xml_bytes, stats


def write_kml_or_kmz(
    album_payload: dict[str, Any],
    output_path: str | Path,
    *,
    fmt: Optional[str] = None,
    include_track: bool = True,
    group_by_day: bool = False,
    include_null_island: bool = False,
) -> AlbumExportStats:
    """Write an Immich album payload to a .kml or .kmz file."""
    out = Path(output_path)
    resolved_fmt = (fmt or out.suffix.lstrip(".") or "kml").lower()
    if resolved_fmt not in ("kml", "kmz"):
        raise ValueError(f"Unsupported output format {resolved_fmt!r}; expected 'kml' or 'kmz'.")

    kml_bytes, stats = build_kml_bytes(
        album_payload,
        include_track=include_track,
        group_by_day=group_by_day,
        include_null_island=include_null_island,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    if resolved_fmt == "kmz":
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("doc.kml", kml_bytes)
    else:
        out.write_bytes(kml_bytes)
    return stats
