"""Photo organiser by date taken (v1.25.0)."""
import os
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from wintune_next.photos import (build_photo_plan, format_photo_report,
                                 media_date)

ROOT = Path(__file__).resolve().parent.parent


def tiff(date_text="2026:12:22 14:30:15", endian="<"):
    # IFD0: DateTime + ExifIFD pointer. ExifIFD: DateTimeOriginal.
    bo = b"II" if endian == "<" else b"MM"
    header = bo + struct.pack(endian + "H", 42) + \
        struct.pack(endian + "I", 8)
    date = date_text.encode() + b"\x00"
    # Layout: header 8, IFD0 (2 + 2*12 + 4 = 30) -> 38,
    # ExifIFD at 38 (2 + 12 + 4 = 18) -> 56, strings at 56.
    ifd0 = struct.pack(endian + "H", 2)
    ifd0 += struct.pack(endian + "HHI", 0x0132, 2, len(date)) + \
        struct.pack(endian + "I", 56)
    ifd0 += struct.pack(endian + "HHI", 0x8769, 4, 1) + \
        struct.pack(endian + "I", 38)
    ifd0 += struct.pack(endian + "I", 0)
    exif = struct.pack(endian + "H", 1)
    exif += struct.pack(endian + "HHI", 0x9003, 2, len(date)) + \
        struct.pack(endian + "I", 56 + len(date))
    exif += struct.pack(endian + "I", 0)
    return header + ifd0 + exif + date + date


def jpeg(date_text="2026:12:22 14:30:15", payload=b"jpegdata"):
    app1 = b"Exif\x00\x00" + tiff(date_text)
    segment = b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    return b"\xff\xd8" + segment + b"\xff\xda" + payload


def box(btype, content):
    return struct.pack(">I", len(content) + 8) + btype + content


def heic(date_text="2025:01:03 09:05:07"):
    exif_blob = struct.pack(">I", 0) + tiff(date_text, ">")
    infe = box(b"infe", b"\x02\x00\x00\x00" +
               struct.pack(">HH", 1, 0) + b"Exif" + b"\x00")
    iinf = box(b"iinf", b"\x00\x00\x00\x00" +
               struct.pack(">H", 1) + infe)
    iloc_content = bytes([0x01, 0, 0, 0, 0x44, 0x00])
    iloc_content += struct.pack(">H", 1)          # item count
    iloc_content += struct.pack(">H", 1)          # item id
    iloc_content += struct.pack(">H", 1)          # method = idat
    iloc_content += struct.pack(">H", 0)          # data ref
    iloc_content += struct.pack(">H", 1)          # extent count
    iloc_content += struct.pack(">I", 0)          # offset in idat
    iloc_content += struct.pack(">I", len(exif_blob))
    iloc = box(b"iloc", iloc_content)
    idat = box(b"idat", exif_blob)
    meta = box(b"meta", b"\x00\x00\x00\x00" + iinf + iloc + idat)
    ftyp = box(b"ftyp", b"heic\x00\x00\x00\x00heicmif1")
    mdat = box(b"mdat", b"\x00" * 64)
    return ftyp + meta + mdat


def mp4_mvhd(utc_dt):
    seconds = int((utc_dt - datetime(1904, 1, 1,
                                     tzinfo=timezone.utc))
                  .total_seconds())
    mvhd = box(b"mvhd", b"\x00\x00\x00\x00" +
               struct.pack(">II", seconds, seconds) +
               b"\x00" * 80)
    return box(b"ftyp", b"mp42\x00\x00\x00\x00mp42") + \
        box(b"moov", mvhd) + box(b"mdat", b"\x00" * 32)


def mov_creationdate(text="2026-12-22T14:30:15+0530"):
    meta = box(b"meta", b"\x00\x00\x00\x00" +
               b"com.apple.quicktime.creationdate\x00" +
               text.encode() + b"\x00")
    return box(b"ftyp", b"qt  \x00\x00\x00\x00qt  ") + \
        box(b"moov", box(b"udta", meta)) + box(b"mdat", b"\x00" * 8)


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def test_jpeg_exif_datetime_original(self):
        date, source = media_date(self.write("IMG_1.JPG", jpeg()))
        self.assertEqual(date, datetime(2026, 12, 22, 14, 30, 15))
        self.assertEqual(source, "exif-datetimeoriginal")

    def test_heic_exif_via_iloc(self):
        date, source = media_date(self.write("IMG_2.HEIC", heic()))
        self.assertEqual(date, datetime(2025, 1, 3, 9, 5, 7))
        self.assertEqual(source, "exif-datetimeoriginal")

    def test_video_creationdate_wall_clock(self):
        date, source = media_date(
            self.write("IMG_3.MOV", mov_creationdate()))
        self.assertEqual(date, datetime(2026, 12, 22, 14, 30, 15))
        self.assertEqual(source, "creationdate")

    def test_video_mvhd_utc_converted(self):
        utc = datetime(2026, 12, 22, 9, 0, 15, tzinfo=timezone.utc)
        from datetime import timedelta
        ist = timezone(timedelta(hours=5, minutes=30))
        date, source = media_date(
            self.write("VID.MP4", mp4_mvhd(utc)), tz=ist)
        self.assertEqual(date, datetime(2026, 12, 22, 14, 30, 15))
        self.assertEqual(source, "creation_time")

    def test_no_metadata_is_none_not_modified(self):
        path = self.write("IMG_4.HEIC", b"not really heic")
        self.assertEqual(media_date(path), (None, None))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "import"
        self.dest = self.root / "Photos"
        self.src.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_rename_and_arrange_by_date_taken(self):
        (self.src / "IMG_1234.HEIC").write_bytes(heic())
        (self.src / "IMG_9.JPG").write_bytes(jpeg())
        plan = build_photo_plan(self.src, self.dest)
        self.assertTrue(plan["ok"], plan["refusals"])
        targets = {Path(e["to"]).name for e in plan["entries"]
                   if e["action"] == "move"}
        self.assertEqual(targets, {
            "2025-01-03_090507_IMG_1234.heic",
            "2026-12-22_143015_IMG_9.jpg"})
        rels = {e["to_rel"] for e in plan["entries"]
                if e["action"] == "move"}
        self.assertIn("2025/01/2025-01-03_090507_IMG_1234.heic", rels)
        self.assertEqual(plan["summary"]["years"], ["2025", "2026"])

    def test_missing_date_skipped_labelled_then_fallback_opt_in(self):
        path = self.src / "IMG_X.HEIC"
        path.write_bytes(b"junk")
        stamp = datetime(2024, 6, 1, 10, 0, 0).timestamp()
        os.utime(path, (stamp, stamp))
        plan = build_photo_plan(self.src, self.dest)
        self.assertEqual(plan["summary"]["move_count"], 0)
        self.assertEqual(plan["summary"]["missing_date_count"], 1)
        self.assertIn("never guessed", format_photo_report(plan))
        plan2 = build_photo_plan(self.src, self.dest,
                                 fallback_modified=True)
        self.assertEqual(plan2["summary"]["move_count"], 1)
        self.assertEqual(plan2["summary"]["fallback_count"], 1)
        entry = plan2["entries"][0]
        self.assertEqual(entry["date_source"], "modified-fallback")
        self.assertIn("2024/06/", entry["to_rel"])

    def test_duplicate_quarantined_never_deleted(self):
        (self.src / "IMG_1.HEIC").write_bytes(heic())
        sub = self.src / "again"
        sub.mkdir()
        (sub / "IMG_1.HEIC").write_bytes(heic())
        plan = build_photo_plan(self.src, self.dest)
        actions = sorted(e["action"] for e in plan["entries"])
        self.assertEqual(actions, ["duplicate", "move"])
        dup = [e for e in plan["entries"]
               if e["action"] == "duplicate"][0]
        self.assertIn("WinTune-Quarantine", dup["to"])

    def test_same_name_different_content_kept_both(self):
        (self.src / "IMG_1.JPG").write_bytes(jpeg(payload=b"aaaa"))
        sub = self.src / "b"
        sub.mkdir()
        (sub / "IMG_1.JPG").write_bytes(jpeg(payload=b"bbbb"))
        plan = build_photo_plan(self.src, self.dest)
        names = sorted(Path(e["to"]).name for e in plan["entries"]
                       if e["action"] == "move")
        self.assertEqual(names, [
            "2026-12-22_143015_IMG_1 (2).jpg",
            "2026-12-22_143015_IMG_1.jpg"])
        self.assertEqual(plan["summary"]["renamed_count"], 1)

    def test_live_photo_pair_and_sidecar_share_photo_date(self):
        (self.src / "IMG_7.HEIC").write_bytes(heic())
        (self.src / "IMG_7.MOV").write_bytes(
            mov_creationdate("2025-01-03T09:05:09+0530"))
        (self.src / "IMG_7.AAE").write_bytes(b"<plist/>")
        plan = build_photo_plan(self.src, self.dest)
        moves = {Path(e["to"]).suffix: e for e in plan["entries"]
                 if e["action"] == "move"}
        self.assertEqual(set(moves), {".heic", ".mov", ".aae"})
        for entry in moves.values():
            self.assertIn("2025-01-03_090507_IMG_7", entry["to"])
        self.assertEqual(moves[".mov"]["date_source"],
                         "live-photo-pair")
        self.assertEqual(moves[".aae"]["date_source"], "sidecar-pair")

    def test_in_place_already_organised_noop(self):
        folder = self.src / "2025" / "01"
        folder.mkdir(parents=True)
        (folder / "2025-01-03_090507_IMG_2.heic").write_bytes(heic())
        plan = build_photo_plan(self.src, self.src)
        self.assertTrue(plan["ok"], plan["refusals"])
        self.assertEqual(plan["summary"]["move_count"], 0)
        self.assertEqual(plan["summary"]["already_count"], 1)

    def test_non_media_left_alone_and_cross_drive_refused(self):
        (self.src / "notes.txt").write_text("hi")
        plan = build_photo_plan(self.src, self.dest)
        self.assertEqual(plan["entries"][0]["action"], "skip")
        cross = build_photo_plan(r"D:\iPhone", r"E:\Photos")
        self.assertFalse(cross["ok"])
        self.assertTrue(any("Cross-drive" in r
                            for r in cross["refusals"]))


class PesterRegressionTests(unittest.TestCase):
    """CI #92 (v1.25.0): 3 Pester fails, 2 root causes."""

    def test_ps_heic_tiff_signature_and_mov_chunks(self):
        lib = (ROOT / "lib" / "PhotoOrganiser.ps1").read_text(
            encoding="utf-8")
        # HEIC Exif item has no Exif prefix: TIFF-signature scan.
        self.assertIn("[byte[]](0x49, 0x49, 0x2A, 0x00)", lib)
        self.assertIn("[byte[]](0x4D, 0x4D, 0x00, 0x2A)", lib)
        # @($head) enumerates byte[] into single bytes.
        self.assertNotIn("$chunks = @($head)", lib)
        self.assertIn("[void]$chunks.Add($head)", lib)

    def test_python_scan_finds_tiff_without_exif_prefix(self):
        from wintune_next.photos import _scan_exif_dates
        import base64
        heic = base64.b64decode(
            "AAAAGGZ0eXBoZWljAAAAAGhlaWNtaWYxAAAAu21ldGEAAAAAAAAAI2lp"
            "bmYAAAAAAAEAAAAVaW5mZQIAAAAAAQAARXhpZgAAAAAgaWxvYwEAAABE"
            "AAABAAEAAQAAAAEAAAAAAAAAZAAAAGxpZGF0AAAAAE1NACoAAAAIAAIB"
            "MgACAAAAFAAAADiHaQAEAAAAAQAAACYAAAAAAAGQAwACAAAAFAAAAEwAA"
            "AAAMjAyNTowMTowMyAwOTowNTowNwAyMDI1OjAxOjAzIDA5OjA1OjA3"
            "AAAAAEhtZGF0AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
        dates = _scan_exif_dates(heic)
        self.assertEqual(
            dates["DateTimeOriginal"].isoformat(),
            "2025-01-03T09:05:07")


class WiringTests(unittest.TestCase):
    def test_surfaces_wired(self):
        lib = (ROOT / "lib" / "PhotoOrganiser.ps1").read_text(
            encoding="utf-8")
        for needle in ("function Get-WTPhotoPlan",
                       "function Organise-WTPhotos",
                       "function Invoke-WTPhotoPlan",
                       "function Undo-WTPhotoOrganise",
                       "DateTimeOriginal", "creationdate",
                       "modified-fallback", "live-photo-pair"):
            self.assertIn(needle, lib)
        bridge = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Invoke-WTBridgePhotos", bridge)
        self.assertIn("Undo-WTPhotoOrganise", bridge)
        bridge_py = (ROOT / "wintune_next" / "bridge.py").read_text(
            encoding="utf-8")
        self.assertIn('"photos"', bridge_py)
        dash = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn('data-bridge-action="photos"', dash)
        self.assertIn("fallback_modified", dash)
        cli = (ROOT / "wintune_next" / "cli.py").read_text(
            encoding="utf-8")
        self.assertIn("photos-plan", cli)
        launcher = (ROOT / "packaging" /
                    "wintune_launcher.py").read_text(encoding="utf-8")
        self.assertIn('"lib/PhotoOrganiser.ps1"', launcher)
        self.assertIn('"collect-photos.ps1"', launcher)
        commands = (ROOT / "commands.ps1").read_text(encoding="utf-8")
        self.assertIn("PhotoOrganiser.ps1", commands)
        actions = (ROOT / "actions.ps1").read_text(encoding="utf-8")
        self.assertIn("Invoke-WTPhotosAction", actions)


if __name__ == "__main__":
    unittest.main()
