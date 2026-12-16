"""Offline unit tests for immich_album_kml (KML 2.2, KMZ, XML safety, and URL validation)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from immich_album_kml import (
    build_kml_bytes,
    fetch_album_json,
    validate_album_id,
    validate_immich_url,
    write_kml_or_kmz,
)
from immich_album_kml.cli import main as cli_main

FIXTURE = Path(__file__).parent / "fixtures" / "sample_album.json"
NS = {"kml": "http://www.opengis.net/kml/2.2"}


class ExporterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_kml_structure_ordering_and_xml_escaping(self) -> None:
        kml_bytes, stats = build_kml_bytes(self.payload, include_track=True, group_by_day=False)
        self.assertEqual(stats.total_assets, 5)
        self.assertEqual(stats.exported_photos, 2)
        self.assertEqual(stats.skipped_without_gps, 3)
        self.assertTrue(stats.include_track)

        # Must be valid UTF-8 XML with no raw <script> tag injection or BEL control char.
        text = kml_bytes.decode("utf-8")
        self.assertNotIn("<script>", text)
        self.assertNotIn("\x07", text)
        self.assertIn("&lt;script&gt;", text)

        root = ET.fromstring(kml_bytes)
        self.assertEqual(root.tag, "{http://www.opengis.net/kml/2.2}kml")
        doc_name = root.find("kml:Document/kml:name", NS)
        self.assertIsNotNone(doc_name)
        self.assertEqual(doc_name.text, "Patagonia & Andes <2026>")

        folders = root.findall("kml:Document/kml:Folder", NS)
        self.assertEqual([f.findtext("kml:name", default="", namespaces=NS) for f in folders], ["Photos", "Route"])

        placemarks = folders[0].findall("kml:Placemark", NS)
        self.assertEqual(len(placemarks), 2)
        # Chronologically sorted: asset-001 (Apr 11) before asset-002 (Apr 12)
        self.assertEqual(placemarks[0].findtext("kml:name", namespaces=NS), "IMG_001_trailhead.jpg")
        self.assertEqual(placemarks[1].findtext("kml:name", namespaces=NS), "IMG_002_glacier.jpg")
        # KML coordinate order is lon,lat,alt
        self.assertEqual(
            placemarks[0].findtext("kml:Point/kml:coordinates", namespaces=NS),
            "-72.886300,-49.331500,405.00",
        )

        # Route LineString connects both points chronologically
        route_coords = folders[1].findtext("kml:Placemark/kml:LineString/kml:coordinates", namespaces=NS)
        self.assertEqual(
            route_coords,
            "-72.886300,-49.331500,405.00 -73.053100,-50.495700,215.40",
        )

    def test_group_by_day_and_kmz_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            kmz_path = Path(tmpdir) / "patagonia.kmz"
            stats = write_kml_or_kmz(self.payload, kmz_path, group_by_day=True, include_track=False)
            self.assertFalse(stats.include_track)
            self.assertTrue(kmz_path.is_file())

            with zipfile.ZipFile(kmz_path, "r") as zf:
                self.assertEqual(zf.namelist(), ["doc.kml"])
                root = ET.fromstring(zf.read("doc.kml"))

            photos_folder = root.find("kml:Document/kml:Folder", NS)
            day_folders = photos_folder.findall("kml:Folder", NS)
            self.assertEqual(
                [df.findtext("kml:name", namespaces=NS) for df in day_folders],
                ["2026-04-11", "2026-04-12"],
            )

    def test_cli_offline_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_kml = Path(tmpdir) / "out.kml"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["--input", str(FIXTURE), "-o", str(out_kml)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_kml.is_file())
            self.assertIn("Exported 2/5 geo-tagged photos", buf.getvalue())
            ET.fromstring(out_kml.read_bytes())


class SecurityValidationTests(unittest.TestCase):
    def test_url_scheme_and_credential_rejection(self) -> None:
        self.assertEqual(validate_immich_url("https://immich.local:2283/"), "https://immich.local:2283")
        for bad in (
            "",
            "file:///etc/passwd",
            "ftp://immich.local",
            "javascript:alert(1)",
            "https://user:pass@immich.local",
            "https://immich.local/has space",
            "not-a-url",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_immich_url(bad)

    def test_album_id_path_traversal_rejection(self) -> None:
        self.assertEqual(validate_album_id("9a8b7c6d-1234_ABCD"), "9a8b7c6d-1234_ABCD")
        for bad in ("", "../users", "abc/def", "abc?foo=1", "abc#frag", "a" * 200):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_album_id(bad)

    def test_api_key_never_leaks_on_http_error(self) -> None:
        secret = "super-secret-immich-key-99999"
        http_err = urllib.error.HTTPError(
            url="https://immich.example/api/albums/test-id",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=None,
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            with self.assertRaises(RuntimeError) as ctx:
                fetch_album_json("https://immich.example", secret, "test-id")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("HTTP 401", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
