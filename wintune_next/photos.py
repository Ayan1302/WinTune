"""Photo organiser by date taken (v1.25.0).

iPhone imports arrive as IMG_1234.HEIC / IMG_1234.MOV with a file
*modified* date that says when they were copied, not when they were
taken. This module plans (read-only) renaming them to
``YYYY-MM-DD_HHmmss_IMG_1234.heic`` and filing them under
``YYYY/MM`` using only metadata inside the file:

* HEIC/HEIF/JPEG: EXIF ``DateTimeOriginal`` (then ``CreateDate``,
  then IFD0 ``DateTime``), parsed with the standard library only --
  HEIC via its ISO-BMFF ``meta``/``iloc`` Exif item, with a bounded
  scan fallback. No conversion, no re-encode, bytes untouched.
* MOV/MP4/M4V: QuickTime ``creationdate`` metadata when present
  (it carries the local wall-clock time), else the ``mvhd``
  creation_time (UTC, converted to local time for the name).
* Live Photo pairs (same folder + stem, photo + video) and .aae/.xmp
  sidecars move together under the photo's date, so a pair never
  splits across seconds or months.
* Missing/unreadable date metadata is *labelled*, never guessed:
  those files are skipped unless the user explicitly opts into the
  file-modified-date fallback, and then every such entry is marked
  ``date_source = "modified-fallback"`` in plan, journal and report.
* Exact duplicates (size + SHA256) are kept aside in
  WinTune-Quarantine, never deleted; same target name with different
  content is kept both, renamed ``name (2)``. Nothing is overwritten.
* Already-organised files (right folder, right name) are reported
  and left alone, so re-running is a no-op.

Applying is the journal-first PowerShell flow in
``lib/PhotoOrganiser.ps1`` (dashboard buttons or commands); this
module only plans, so the rules are unit-tested cross-platform.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .relocate import _managed, _normal, _segments, _under, drive_letter

PHOTO_EXTS = {".heic", ".heif", ".jpg", ".jpeg"}
VIDEO_EXTS = {".mov", ".mp4", ".m4v"}
SIDECAR_EXTS = {".aae", ".xmp"}
MEDIA_EXTS = PHOTO_EXTS | VIDEO_EXTS
_SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
_SKIP_SUFFIXES = {".lnk", ".url"}
_MAC_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)
_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_(.+)$")
_ISO_DATE_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?")

CALM_REFUSALS = {
    "no_source": (
        "Choose the folder your photos are in.",
        "Add the import folder path, then preview again."),
    "drive_root": (
        "That is a whole drive, and WinTune never reorganises a "
        "whole drive.",
        "Pick the specific photo folder inside it instead."),
    "source_missing": (
        "WinTune could not find that photo folder.",
        "Check the path for typos, or pick the folder again. "
        "Nothing was moved."),
    "source_protected": (
        "That is a game, app or Windows system folder.",
        "Pick a personal photo folder instead."),
    "destination_protected": (
        "That destination is inside a game, app or Windows system "
        "folder, so WinTune will not put photos there.",
        "Choose a personal destination instead."),
    "cross_drive": (
        "The destination is on a different drive, so this copies "
        "every byte and can take a long time.",
        "Preview the plan and tick the understanding box before "
        "Apply unlocks (advanced: -AllowCrossDrive)."),
    "insufficient_space": (
        "There is not enough free space on the destination drive, "
        "so WinTune will not start a copy it cannot finish.",
        "Free up space there yourself, or choose another drive, "
        "then preview again."),
    "unreadable": (
        "WinTune could not read part of the folder, so the preview "
        "would be incomplete.",
        "Check permissions / close apps locking those files, "
        "then preview again. Nothing was moved."),
}


def calm_refusal(code: str, raw: str) -> dict:
    calm, suggestion = CALM_REFUSALS.get(
        code, ("WinTune will not organise these photos.",
               "Pick a personal photo folder and destination, "
               "then preview again."))
    return {"code": code, "message": raw, "calm": calm,
            "suggestion": suggestion}


# ------------------------------------------------------------------
# Metadata parsing (stdlib only, bounded reads)
# ------------------------------------------------------------------

def _plausible(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.year < 1990 or dt.year > 2100:
        return None
    if dt.month == 1 and dt.day == 1 and dt.hour == 0 \
            and dt.minute == 0 and dt.second == 0 \
            and dt.year in (1904, 1970, 1980):
        return None
    return dt


def _parse_exif_datetime(text: str) -> datetime | None:
    text = (text or "").strip().strip("\x00").strip()
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y:%m:%d %H:%M"):
        try:
            return _plausible(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


_TIFF_TYPES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _tiff_dates(data: bytes, base: int = 0) -> dict:
    """EXIF dates from a TIFF block starting at ``base``.

    Returns {tag_name: datetime} for DateTimeOriginal/CreateDate/
    DateTime. Bounded and defensive: any structural surprise yields
    fewer dates, never an exception.
    """
    out: dict[str, datetime] = {}
    try:
        if data[base:base + 2] == b"II":
            endian = "<"
        elif data[base:base + 2] == b"MM":
            endian = ">"
        else:
            return out
        magic = struct.unpack_from(endian + "H", data, base + 2)[0]
        if magic != 42:
            return out
        ifd0 = struct.unpack_from(endian + "I", data, base + 4)[0]

        def read_ifd(offset: int, depth: int = 0):
            tags = {}
            if depth > 3 or offset <= 0 or base + offset + 2 > len(data):
                return tags
            count = struct.unpack_from(
                endian + "H", data, base + offset)[0]
            if count > 512:
                return tags
            for i in range(count):
                entry = base + offset + 2 + i * 12
                if entry + 12 > len(data):
                    break
                tag, typ, num = struct.unpack_from(
                    endian + "HHI", data, entry)
                size = _TIFF_TYPES.get(typ, 1) * num
                if size <= 4:
                    raw = data[entry + 8:entry + 8 + size]
                else:
                    ptr = struct.unpack_from(
                        endian + "I", data, entry + 8)[0]
                    if base + ptr + size > len(data) or size > 65536:
                        continue
                    raw = data[base + ptr:base + ptr + size]
                tags[tag] = (typ, num, raw)
            return tags

        def ascii_tag(tags, tag):
            item = tags.get(tag)
            if not item:
                return None
            return item[2].split(b"\x00")[0].decode(
                "ascii", "ignore")

        def long_tag(tags, tag):
            item = tags.get(tag)
            if not item or len(item[2]) < 4:
                return None
            return struct.unpack(endian + "I", item[2][:4])[0]

        ifd0_tags = read_ifd(ifd0)
        dt = _parse_exif_datetime(ascii_tag(ifd0_tags, 0x0132) or "")
        if dt:
            out["DateTime"] = dt
        exif_ptr = long_tag(ifd0_tags, 0x8769)
        if exif_ptr:
            exif_tags = read_ifd(exif_ptr, depth=1)
            for tag, name in ((0x9003, "DateTimeOriginal"),
                              (0x9004, "CreateDate")):
                dt = _parse_exif_datetime(
                    ascii_tag(exif_tags, tag) or "")
                if dt:
                    out[name] = dt
    except (struct.error, IndexError, OverflowError):
        return out
    return out


def _jpeg_exif_dates(path: Path) -> dict:
    try:
        with open(path, "rb") as fh:
            head = fh.read(1024 * 1024)
    except OSError:
        return {}
    if not head.startswith(b"\xff\xd8"):
        return {}
    pos = 2
    while pos + 4 <= len(head):
        if head[pos] != 0xFF:
            break
        marker = head[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = struct.unpack_from(">H", head, pos + 2)[0]
        if length < 2 or pos + 2 + length > len(head) + 2:
            break
        segment = head[pos + 4:pos + 2 + length]
        if marker == 0xE1 and segment.startswith(b"Exif\x00\x00"):
            return _tiff_dates(segment, 6)
        if marker == 0xDA:  # start of scan: metadata is over
            break
        pos += 2 + length
    return {}


def _iter_boxes(fh, start: int, end: int, depth: int = 0):
    """Yield (type, content_start, content_end) for ISO-BMFF boxes."""
    pos = start
    while pos + 8 <= end and depth <= 6:
        fh.seek(pos)
        header = fh.read(16)
        if len(header) < 8:
            return
        size = struct.unpack(">I", header[:4])[0]
        btype = header[4:8]
        header_len = 8
        if size == 1:
            if len(header) < 16:
                return
            size = struct.unpack(">Q", header[8:16])[0]
            header_len = 16
        elif size == 0:
            size = end - pos
        if size < header_len or pos + size > end + 8:
            return
        yield btype, pos + header_len, min(pos + size, end)
        pos += size


def _heic_exif_dates(path: Path) -> dict:
    """EXIF dates from a HEIC/HEIF file via meta/iloc, scan fallback."""
    try:
        file_size = path.stat().st_size
        with open(path, "rb") as fh:
            exif_items = {}   # item_id -> True for 'Exif' items
            locations = {}    # item_id -> [(offset, length)]
            idat = None
            for btype, cstart, cend in _iter_boxes(fh, 0, file_size):
                if btype != b"meta":
                    continue
                # meta is a full box: 4 bytes version/flags first.
                for ctype, s, e in _iter_boxes(fh, cstart + 4, cend, 1):
                    if ctype == b"idat":
                        idat = (s, e)
                    elif ctype == b"iinf":
                        fh.seek(s)
                        blob = fh.read(min(e - s, 1024 * 1024))
                        version = blob[0] if blob else 0
                        pos = 4 + (2 if version == 0 else 4)
                        # infe boxes follow the entry count.
                        import io as _io
                        for itype, is_, ie in _iter_boxes(
                                _io.BytesIO(blob), pos, len(blob), 2):
                            if itype != b"infe":
                                continue
                            item = blob[is_:ie]
                            if len(item) < 8:
                                continue
                            iver = item[0]
                            if iver >= 2 and len(item) >= 12:
                                item_id = struct.unpack_from(
                                    ">H", item, 4)[0]
                                item_type = item[8:12]
                                if item_type == b"Exif":
                                    exif_items[item_id] = True
                    elif ctype == b"iloc":
                        fh.seek(s)
                        blob = fh.read(min(e - s, 4 * 1024 * 1024))
                        locations.update(_parse_iloc(blob))
            for item_id in exif_items:
                for offset, length, method in locations.get(item_id, []):
                    if method == 1 and idat:
                        offset = idat[0] + offset
                    if length <= 0 or length > 8 * 1024 * 1024:
                        continue
                    fh.seek(offset)
                    blob = fh.read(length)
                    dates = _exif_blob_dates(blob)
                    if dates:
                        return dates
            # Fallback: bounded scan for an Exif TIFF block (some
            # writers use layouts the iloc walk above does not cover).
            fh.seek(0)
            head = fh.read(16 * 1024 * 1024)
            return _scan_exif_dates(head)
    except (OSError, struct.error, IndexError, OverflowError):
        return {}


def _parse_iloc(blob: bytes) -> dict:
    out: dict[int, list] = {}
    try:
        if len(blob) < 6:
            return out
        version = blob[0]
        offset_size = blob[4] >> 4
        length_size = blob[4] & 0x0F
        base_offset_size = blob[5] >> 4
        index_size = (blob[5] & 0x0F) if version in (1, 2) else 0
        pos = 6
        if version < 2:
            item_count = struct.unpack_from(">H", blob, pos)[0]
            pos += 2
        else:
            item_count = struct.unpack_from(">I", blob, pos)[0]
            pos += 4
        if item_count > 10000:
            return out

        def take(nbytes):
            nonlocal pos
            if nbytes == 0:
                return 0
            value = int.from_bytes(blob[pos:pos + nbytes], "big")
            pos += nbytes
            return value

        for _ in range(item_count):
            if version < 2:
                item_id = struct.unpack_from(">H", blob, pos)[0]
                pos += 2
            else:
                item_id = struct.unpack_from(">I", blob, pos)[0]
                pos += 4
            method = 0
            if version in (1, 2):
                method = struct.unpack_from(">H", blob, pos)[0] & 0xF
                pos += 2
            pos += 2  # data_reference_index
            base_offset = take(base_offset_size)
            extent_count = struct.unpack_from(">H", blob, pos)[0]
            pos += 2
            extents = []
            for _ in range(extent_count):
                if version in (1, 2) and index_size:
                    take(index_size)
                offset = take(offset_size)
                length = take(length_size)
                extents.append((base_offset + offset, length, method))
            out[item_id] = extents
    except (struct.error, IndexError, OverflowError):
        return out
    return out


def _exif_blob_dates(blob: bytes) -> dict:
    # HEIF Exif item: 4-byte offset to TIFF header, then TIFF.
    if len(blob) > 4:
        offset = struct.unpack(">I", blob[:4])[0]
        if 0 <= offset < len(blob) - 8:
            dates = _tiff_dates(blob, 4 + offset)
            if dates:
                return dates
    if blob.startswith(b"Exif\x00\x00"):
        return _tiff_dates(blob, 6)
    return _tiff_dates(blob, 0) or _scan_exif_dates(blob)


def _scan_exif_dates(head: bytes) -> dict:
    best: dict = {}
    start = 0
    while True:
        idx = head.find(b"Exif\x00\x00", start)
        if idx < 0 or idx > 16 * 1024 * 1024:
            break
        dates = _tiff_dates(head, idx + 6)
        if "DateTimeOriginal" in dates:
            return dates
        if dates and not best:
            best = dates
        start = idx + 6
    if best:
        return best
    # HEIC Exif items (iloc/idat) carry a 4-byte offset then TIFF,
    # with no Exif prefix; scan TIFF signatures as the
    # PowerShell mirror does. Only plausible dates are returned.
    for sig in (b"II*\x00", b"MM\x00*"):
        start = 0
        while True:
            idx = head.find(sig, start)
            if idx < 0 or idx > 16 * 1024 * 1024:
                break
            dates = _tiff_dates(head, idx)
            if "DateTimeOriginal" in dates:
                return dates
            if dates and not best:
                best = dates
            start = idx + 4
    return best


def _video_dates(path: Path, tz=None) -> dict:
    """QuickTime creationdate (local) else mvhd creation_time (UTC)."""
    found: dict[str, datetime] = {}
    try:
        file_size = path.stat().st_size
        with open(path, "rb") as fh:
            # Bounded scan of head + tail: moov (metadata) sits at
            # one end or the other in practice; never read a whole
            # multi-GB video to find a date.
            chunks = []
            fh.seek(0)
            chunks.append(fh.read(8 * 1024 * 1024))
            if file_size > 16 * 1024 * 1024:
                fh.seek(file_size - 8 * 1024 * 1024)
                chunks.append(fh.read(8 * 1024 * 1024))
            blob = b"\n".join(chunks)
    except OSError:
        return found
    # com.apple.quicktime.creationdate value, e.g.
    # 2026-12-22T14:30:15+0530 -- wall-clock local time as taken.
    idx = blob.find(b"creationdate")
    if idx >= 0:
        match = _ISO_DATE_RE.search(
            blob[idx:idx + 512].decode("ascii", "ignore"))
        if match:
            dt = _iso_match_datetime(match)
            if dt:
                found["creationdate"] = dt
                return found
    # mvhd/tkhd/mdhd creation_time: seconds since 1904-01-01 UTC.
    for box in (b"mvhd", b"tkhd", b"mdhd"):
        start = 0
        while True:
            idx = blob.find(box, start)
            if idx < 0:
                break
            start = idx + 4
            if idx + 12 > len(blob):
                continue
            version = blob[idx + 4]
            try:
                if version == 1:
                    seconds = struct.unpack_from(
                        ">Q", blob, idx + 8)[0]
                elif version == 0:
                    seconds = struct.unpack_from(
                        ">I", blob, idx + 8)[0]
                else:
                    continue
            except struct.error:
                continue
            if seconds <= 0:
                continue
            try:
                utc = _MAC_EPOCH + timedelta(seconds=seconds)
            except OverflowError:
                continue
            local = utc.astimezone(tz).replace(tzinfo=None) \
                if tz else utc.astimezone().replace(tzinfo=None)
            if _plausible(local):
                found["creation_time"] = local
                return found
    return found


def _iso_match_datetime(match) -> datetime | None:
    try:
        dt = datetime(*(int(match.group(i)) for i in range(1, 7)))
    except ValueError:
        return None
    return _plausible(dt)


def media_date(path: Path, tz=None) -> tuple[datetime | None, str | None]:
    """(date taken, source label) from inside the file, or (None, None)."""
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        dates = _jpeg_exif_dates(path)
    elif ext in (".heic", ".heif"):
        dates = _heic_exif_dates(path)
    elif ext in VIDEO_EXTS:
        dates = _video_dates(path, tz=tz)
        for name in ("creationdate", "creation_time"):
            if name in dates:
                return dates[name], name
        return None, None
    else:
        return None, None
    for name in ("DateTimeOriginal", "CreateDate", "DateTime"):
        if name in dates:
            return dates[name], "exif-" + name.lower()
    return None, None


# ------------------------------------------------------------------
# Planning
# ------------------------------------------------------------------

def validate_photos(source, destination, *,
                    source_exists=None,
                    allow_cross_drive: bool = False) -> dict:
    refusals: list[str] = []
    details: list[dict] = []

    def refuse(code, raw):
        refusals.append(raw)
        details.append(calm_refusal(code, raw))

    src = _normal(source or "")
    dest = _normal(destination or "")
    if not src:
        refuse("no_source", "No source folder was given.")
    for label, value, code in (
            ("Source", src, "source_protected"),
            ("Destination", dest, "destination_protected")):
        leaf = _segments(value)[-1] if _segments(value) else ""
        if not leaf:
            refuse("drive_root",
                   f"{label} '{value}' is a drive root or empty.")
        elif _managed(value):
            refuse(code, f"{label} is (or is inside) a system/app/"
                         f"game folder: {value}")
    if source_exists is False:
        refuse("source_missing",
               f"Source folder does not exist (or is not a "
               f"folder): {src}")
    src_drive, dest_drive = drive_letter(src), drive_letter(dest)
    cross_drive = bool(dest_drive and src_drive != dest_drive)
    warnings = [
        "Dates come from inside each file (EXIF DateTimeOriginal / "
        "video creation_time), never the modified date -- unless "
        "you tick the labelled fallback for files with no date.",
        "Nothing is converted or re-encoded; HEIC stays HEIC, "
        "byte for byte.",
        "Exact duplicates are kept aside in WinTune-Quarantine "
        "(a move, never a delete); same-name different files are "
        "kept both, renamed 'name (2)'.",
    ]
    if cross_drive:
        if allow_cross_drive:
            warnings.append(
                "CROSS-DRIVE: files are copied byte for byte, then "
                "the originals removed by Windows. Needs free space "
                "on the destination drive; interruptions leave "
                "partial copies (journalled, never auto-deleted).")
        else:
            refuse("cross_drive",
                   f"Cross-drive organise refused by default: "
                   f"{src} -> {dest} copies every byte. Allow it "
                   "explicitly only if intended.")
    return {"ok": not refusals, "source": src, "destination": dest,
            "cross_drive": cross_drive,
            "requires_acknowledgement": cross_drive,
            "refusals": refusals, "refusal_details": details,
            "warnings": warnings}


def _sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _walk(root: Path, exclude: Path | None = None):
    dirs, files, errors = [], [], []
    if not root.is_dir():
        return dirs, files, errors
    exclude_resolved = None
    if exclude is not None:
        try:
            exclude_resolved = exclude.resolve()
        except OSError:
            exclude_resolved = None

    def _onerror(exc):
        errors.append({"path": str(getattr(exc, "filename", root)),
                       "error": str(exc)})

    for dirpath, dirnames, filenames in os.walk(
            root, onerror=_onerror):
        dirnames.sort(key=str.lower)
        keep = []
        for name in dirnames:
            full = Path(dirpath) / name
            if exclude_resolved is not None:
                try:
                    if full.resolve() == exclude_resolved:
                        continue  # destination inside source: done
                except OSError:
                    pass
            if full.is_symlink():
                files.append(full.relative_to(root).as_posix())
                continue
            dirs.append(full.relative_to(root).as_posix())
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames, key=str.lower):
            files.append((Path(dirpath) / name)
                         .relative_to(root).as_posix())
    return dirs, files, errors


def _renamed_name(name: str, taken: set[str]) -> str | None:
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    for n in range(2, 10000):
        candidate = f"{stem} ({n}){ext}"
        if candidate.lower() not in taken:
            return candidate
    return None


def _target_name(original: str, taken_at: datetime) -> str:
    stem = Path(original).stem
    ext = Path(original).suffix.lower()
    match = _PREFIX_RE.match(stem)
    if match:
        stem = match.group(1)
    return f"{taken_at:%Y-%m-%d_%H%M%S}_{stem}{ext}"


def build_photo_plan(source, destination, *,
                     allow_cross_drive: bool = False,
                     fallback_modified: bool = False,
                     quarantine_root=None,
                     destination_free_bytes: int | None = None,
                     tz=None) -> dict:
    """Scan source + destination and build the organise plan.

    Read-only. ``destination`` may be the source itself or a folder
    inside it (organise in place into YYYY/MM); the destination
    subtree is then excluded from the scan.
    """
    src_path = Path(source or "")
    dest_path = Path(destination or "")
    check = validate_photos(
        str(src_path), str(dest_path),
        source_exists=src_path.is_dir(),
        allow_cross_drive=allow_cross_drive)
    plan = {
        "ok": check["ok"], "source": str(src_path),
        "destination": str(dest_path),
        "destination_exists": dest_path.is_dir(),
        "cross_drive": check["cross_drive"],
        "requires_acknowledgement": check["requires_acknowledgement"],
        "fallback_modified": bool(fallback_modified),
        "refusals": check["refusals"],
        "refusal_details": check["refusal_details"],
        "warnings": check["warnings"],
        "entries": [], "errors": [], "summary": {},
    }
    if not check["ok"]:
        plan["summary"] = _summary(plan)
        return plan

    quarantine = Path(quarantine_root) if quarantine_root else \
        dest_path.parent / "WinTune-Quarantine"
    dest_inside_src = _under(_normal(str(dest_path)),
                             _normal(str(src_path)))
    src_inside_dest = _under(_normal(str(src_path)),
                             _normal(str(dest_path)))

    # Destination index for duplicate proof + taken names. When the
    # source sits inside the destination, its own files are not
    # "already in the destination" canonical copies.
    dest_dirs, dest_files, walk_errors = _walk(dest_path)
    taken: set[str] = set()          # dest rel-lower, all names
    size_groups: dict[int, list[dict]] = {}
    for rel in dest_dirs + dest_files:
        taken.add(rel.lower())
    for rel in dest_files:
        full = dest_path / rel
        if src_inside_dest and _under(_normal(str(full)),
                                     _normal(str(src_path))):
            continue
        if full.is_symlink():
            continue
        try:
            size = full.stat().st_size
        except OSError as exc:
            walk_errors.append({"path": str(full), "error": str(exc)})
            continue
        entry = {"path": str(full), "size": size, "hash": None,
                 "origin": "destination"}
        size_groups.setdefault(size, []).append(entry)

    _src_dirs, src_files, src_errors = _walk(
        src_path, exclude=dest_path if dest_inside_src else None)
    walk_errors.extend(src_errors)

    items: list[dict] = []
    for rel in src_files:
        full = src_path / rel
        ext = full.suffix.lower()
        skip = None
        if full.name.lower() in _SKIP_NAMES:
            skip = "system file -- left where it is"
        elif ext in _SKIP_SUFFIXES:
            skip = "shortcut -- left where it is"
        elif full.is_symlink():
            skip = "link/junction -- left where it is"
        elif len(str(full)) > 260:
            skip = "very long path -- skipped; shorten a folder " \
                   "name above it"
        try:
            stat = full.stat()
            size = stat.st_size
            modified = datetime.fromtimestamp(stat.st_mtime)
        except OSError:
            skip = skip or "could not be read -- skipped"
            size, modified = 0, None
        item = {"from": str(full), "rel": rel, "size": size,
                "hash": None, "skip": skip, "origin": "source",
                "ext": ext, "modified": modified,
                "date": None, "date_source": None}
        items.append(item)
        if not skip and ext in MEDIA_EXTS | SIDECAR_EXTS:
            size_groups.setdefault(size, []).append(item)

    # Dates: media first, then Live Photo / sidecar pairing.
    by_stem: dict[str, list[dict]] = {}
    for item in items:
        if item["skip"]:
            continue
        if item["ext"] in MEDIA_EXTS:
            date, label = media_date(Path(item["from"]), tz=tz)
            item["date"], item["date_source"] = date, label
            key = str(Path(item["from"]).with_suffix("")).lower()
            by_stem.setdefault(key, []).append(item)
    for group in by_stem.values():
        photos = [i for i in group if i["ext"] in PHOTO_EXTS
                  and i["date"]]
        if photos and len(group) > 1:
            # Live Photo: the still's date names the pair.
            anchor = photos[0]
            for item in group:
                if item is not anchor:
                    item["date"] = anchor["date"]
                    item["date_source"] = "live-photo-pair"
    for item in items:
        if item["skip"] or item["ext"] not in SIDECAR_EXTS:
            continue
        key = str(Path(item["from"]).with_suffix("")).lower()
        partners = [i for i in by_stem.get(key, []) if i["date"]]
        if partners:
            item["date"] = partners[0]["date"]
            item["date_source"] = "sidecar-pair"
    for item in items:
        if item["skip"] or item["ext"] not in MEDIA_EXTS | SIDECAR_EXTS:
            continue
        if item["date"] is None and fallback_modified \
                and item["modified"] is not None:
            item["date"] = item["modified"]
            item["date_source"] = "modified-fallback"

    # Hash only same-size candidates (duplicate proof).
    for size, group in size_groups.items():
        if len(group) < 2:
            continue
        for item in group:
            item["hash"] = _sha256(Path(
                item["path"] if item["origin"] == "destination"
                else item["from"]))
    unhashable_dest_sizes = {
        size for size, group in size_groups.items()
        if len(group) > 1 and any(
            i["origin"] == "destination" and i["hash"] is None
            for i in group)}
    canonical: dict[str, dict] = {}
    for group in size_groups.values():
        for item in group:
            if item["origin"] == "destination" and item["hash"]:
                canonical.setdefault(item["hash"], item)

    q_dirs, q_files, _q = _walk(quarantine)
    aside_taken = {rel.lower() for rel in q_dirs + q_files}

    entries: list[dict] = []
    for item in items:
        base = {"from": item["from"], "rel": item["rel"],
                "size": item["size"], "sha256": item["hash"],
                "date_taken": (item["date"].isoformat(sep=" ")
                               if item["date"] else None),
                "date_source": item["date_source"]}
        if item["skip"]:
            entries.append({**base, "action": "skip", "to": None,
                            "reason": item["skip"]})
            continue
        if item["ext"] not in MEDIA_EXTS | SIDECAR_EXTS:
            entries.append({**base, "action": "skip", "to": None,
                            "reason": "not a photo/video -- left "
                                      "where it is"})
            continue
        if item["date"] is None:
            entries.append({
                **base, "action": "skip", "to": None,
                "reason": "no date inside the file (no EXIF/"
                          "creation_time) -- skipped, never guessed; "
                          "tick the labelled modified-date fallback "
                          "to include it"})
            continue
        if item["hash"] is None and len(
                size_groups.get(item["size"], [])) > 1:
            entries.append({
                **base, "action": "skip", "to": None,
                "reason": "could not be hashed to prove it is not "
                          "a duplicate -- skipped"})
            continue
        if item["size"] in unhashable_dest_sizes \
                and len(size_groups.get(item["size"], [])) > 1:
            entries.append({
                **base, "action": "skip", "to": None,
                "reason": "a same-size destination file could not "
                          "be hashed -- skipped rather than risk a "
                          "duplicate"})
            continue
        target_rel = (f"{item['date']:%Y}/{item['date']:%m}/"
                      f"{_target_name(Path(item['from']).name, item['date'])}")
        target = dest_path / target_rel
        if os.path.normcase(str(target)) == \
                os.path.normcase(item["from"]):
            entries.append({**base, "action": "already", "to": None,
                            "reason": "already organised (right "
                                      "folder, right name)"})
            if item["hash"]:
                canonical.setdefault(item["hash"],
                                     {"path": item["from"]})
            continue
        if item["hash"] and item["hash"] in canonical:
            kept = canonical[item["hash"]]
            aside_rel = f"photos/{target_rel}"
            if aside_rel.lower() in aside_taken or \
                    os.path.lexists(quarantine / aside_rel):
                parent, _, name = aside_rel.rpartition("/")
                renamed = _renamed_name(
                    name, {r.rpartition("/")[2].lower()
                           for r in aside_taken
                           if r.rpartition("/")[0] == parent})
                aside_rel = f"{parent}/{renamed}" if renamed else None
            if aside_rel is None:
                entries.append({**base, "action": "skip", "to": None,
                                "reason": "no free quarantine name; "
                                          "skipped rather than "
                                          "overwrite"})
                continue
            aside_taken.add(aside_rel.lower())
            entries.append({
                **base, "action": "duplicate",
                "to": str(quarantine / aside_rel),
                "kept": kept.get("path"),
                "reason": "exact duplicate (same size + SHA256) of "
                          "a file already kept; kept aside in "
                          "quarantine, never deleted"})
            continue
        renamed = False
        if target_rel.lower() in taken or os.path.lexists(target):
            parent_rel = target_rel.rpartition("/")[0]
            siblings = {r.rpartition("/")[2].lower() for r in taken
                        if r.rpartition("/")[0] == parent_rel}
            new_name = _renamed_name(
                target_rel.rpartition("/")[2], siblings)
            if new_name is None:
                entries.append({**base, "action": "skip", "to": None,
                                "reason": "no free destination name; "
                                          "skipped rather than "
                                          "overwrite"})
                continue
            target_rel = f"{parent_rel}/{new_name}"
            target = dest_path / target_rel
            renamed = True
        taken.add(target_rel.lower())
        entry = {**base, "action": "move", "to": str(target),
                 "to_rel": target_rel, "renamed": renamed,
                 "reason": ("same name, different file -- kept "
                            "both, renamed" if renamed else None)}
        entries.append(entry)
        if item["hash"]:
            canonical.setdefault(item["hash"], {"path": str(target)})

    plan["entries"] = entries
    plan["quarantine_root"] = str(quarantine)
    plan["errors"] = walk_errors
    if walk_errors:
        plan["ok"] = False
        raw = ("Could not read part of the folders: "
               + "; ".join(e["path"] for e in walk_errors[:5]))
        plan["refusals"] = list(plan["refusals"]) + [raw]
        plan["refusal_details"] = list(plan["refusal_details"]) + \
            [calm_refusal("unreadable", raw)]
    summary = _summary(plan)
    if plan["cross_drive"] and allow_cross_drive:
        need = summary["move_bytes"] + summary["duplicate_bytes"]
        free = destination_free_bytes
        if free is None:
            probe = dest_path
            while not probe.exists() and probe.parent != probe:
                probe = probe.parent
            try:
                free = shutil.disk_usage(probe).free
            except OSError:
                free = None
        summary["destination_free_bytes"] = free
        summary["copy_bytes"] = need
        if free is not None and free < need:
            plan["ok"] = False
            raw = ("Not enough free space on the destination "
                   f"drive: {need} bytes to copy, {free} bytes free.")
            plan["refusals"] = list(plan["refusals"]) + [raw]
            plan["refusal_details"] = \
                list(plan["refusal_details"]) + \
                [calm_refusal("insufficient_space", raw)]
    plan["summary"] = summary
    return plan


def _summary(plan: dict) -> dict:
    entries = plan.get("entries") or []
    moves = [e for e in entries if e["action"] == "move"]
    dups = [e for e in entries if e["action"] == "duplicate"]
    skips = [e for e in entries if e["action"] == "skip"]
    already = [e for e in entries if e["action"] == "already"]
    move_bytes = sum(e["size"] for e in moves)
    years = sorted({e["date_taken"][:4] for e in moves + dups
                    if e.get("date_taken")})
    return {
        "count": len(moves),
        "move_count": len(moves),
        "move_bytes": move_bytes,
        "total_bytes": move_bytes,
        "total_mb": round(move_bytes / (1024 * 1024), 1),
        "renamed_count": sum(1 for e in moves if e.get("renamed")),
        "duplicate_count": len(dups),
        "duplicate_bytes": sum(e["size"] for e in dups),
        "skipped_count": len(skips),
        "missing_date_count": sum(
            1 for e in skips
            if (e.get("reason") or "").startswith("no date inside")),
        "fallback_count": sum(
            1 for e in moves + dups
            if e.get("date_source") == "modified-fallback"),
        "already_count": len(already),
        "years": years,
        "destination": plan.get("destination"),
        "cross_drive": plan.get("cross_drive", False),
        "requires_acknowledgement":
            plan.get("requires_acknowledgement", False),
        "preview": [{"from": e["from"], "to": e["to"]}
                    for e in moves[:10]],
        "more": max(0, len(moves) - 10),
    }


def format_photo_report(plan: dict) -> str:
    s = plan.get("summary") or _summary(plan)
    lines = [
        "Photo organiser plan (DRY-RUN -- nothing moved)",
        f"  {plan.get('source')} -> {plan.get('destination')}"
        "  (YYYY/MM by date taken)",
        f"  move: {s.get('move_count', 0)} file(s), "
        f"{s.get('total_mb', 0)} MB"
        + (f"; years {', '.join(s['years'])}" if s.get("years")
           else "")
        + (f"; {s['renamed_count']} renamed 'name (2)' to keep both"
           if s.get("renamed_count") else ""),
        f"  exact duplicates kept aside in quarantine: "
        f"{s.get('duplicate_count', 0)} (never deleted)",
        f"  already organised: {s.get('already_count', 0)}",
        f"  skipped (stay where they are): "
        f"{s.get('skipped_count', 0)}"
        + (f" -- {s['missing_date_count']} with no date inside "
           "the file (labelled, never guessed)"
           if s.get("missing_date_count") else ""),
    ]
    if s.get("fallback_count"):
        lines.append(
            f"  NOTE: {s['fallback_count']} file(s) use the "
            "labelled modified-date fallback (you opted in); "
            "their date may be the copy date, not the taken date.")
    if plan.get("cross_drive"):
        lines.append("  CROSS-DRIVE: every byte copied; explicit "
                     "acknowledgement required before apply.")
    for entry in (plan.get("entries") or [])[:20]:
        if entry["action"] in ("skip", "already"):
            lines.append(f"  {entry['action']}: {entry['from']} "
                         f"({entry.get('reason')})")
        else:
            label = entry.get("date_source") or ""
            lines.append(f"  {entry['action']}: {entry['from']} -> "
                         f"{entry['to']}  [{label}]")
    if len(plan.get("entries") or []) > 20:
        lines.append(f"  ... and {len(plan['entries']) - 20} more")
    for refusal in plan.get("refusals") or []:
        lines.append(f"  REFUSED: {refusal}")
    for warning in plan.get("warnings") or []:
        lines.append(f"  note: {warning}")
    lines.append("  verdict: " + (
        "safe to apply after review (dashboard buttons or "
        "Organise-WTPhotos -Apply)" if plan.get("ok")
        else "do not apply"))
    return "\n".join(lines)
