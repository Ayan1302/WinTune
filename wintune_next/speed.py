"""Live internet speed test (v1.27.0): download/upload/ping.

Plain idea: download some empty test data, upload some empty test
data, time both. No files, no personal data -- the payload is zero
bytes generated in memory, and the only thing the test server sees
is what any website sees (your IP address, needed to send data
back). Results stay on this PC in backups/speed/speed.json.

Default endpoint is Cloudflare's public speed-test service
(speed.cloudflare.com), the same backend as speed.cloudflare.com in
a browser. It is configurable (--endpoint / WINTUNE_SPEED_ENDPOINT)
for people who prefer another server, but must be https (http is
allowed only for localhost, for testing). Honest limits: one test
is a snapshot -- evening congestion, other devices, and server
distance all move the number, so WinTune compares medians of your
own past tests instead of declaring winners from one run.
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import __version__

SCHEMA_VERSION = 1
SPEED_REL = Path("backups") / "speed" / "speed.json"
MAX_ENTRIES = 200
DEFAULT_ENDPOINT = "https://speed.cloudflare.com"
ENV_ENDPOINT = "WINTUNE_SPEED_ENDPOINT"
USER_AGENT = f"WinTune/{__version__} speed-test"
# Sizes: big enough to get past slow-start, small enough that a
# test on a metered connection is not a nasty surprise (~35 MB
# total worst case, said out loud in the UI before starting).
DOWNLOAD_BYTES = 25_000_000
UPLOAD_BYTES = 10_000_000
PING_SAMPLES = 8
CHUNK = 262_144
TIMEOUT = 30


class SpeedError(Exception):
    """Speed test refused/failed -- calm, nothing changed."""


class SpeedCancelled(Exception):
    """User pressed Stop. Partial numbers are discarded."""


def speed_path(work_dir: Path | str) -> Path:
    return Path(work_dir) / SPEED_REL


def resolve_endpoint(endpoint: str | None = None) -> str:
    raw = (endpoint or os.environ.get(ENV_ENDPOINT)
           or DEFAULT_ENDPOINT).strip().rstrip("/")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return raw
    if parsed.scheme == "http" and host in (
            "localhost", "127.0.0.1", "::1"):
        return raw
    raise SpeedError(
        "Speed-test endpoint must be an https address "
        f"(got '{raw}'). Nothing was tested or changed.")


def _request(url: str, data: bytes | None = None):
    req = urllib.request.Request(
        url, data=data,
        headers={"User-Agent": USER_AGENT,
                 "Cache-Control": "no-store"},
        method="POST" if data is not None else "GET")
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise SpeedCancelled()


def measure_latency(endpoint: str, *, cancel=None,
                    opener=_request) -> dict:
    """Ping = round trip of a tiny request; jitter = wobble."""
    samples: list[float] = []
    for _ in range(PING_SAMPLES):
        _check_cancel(cancel)
        start = time.perf_counter()
        try:
            with opener(f"{endpoint}/__down?bytes=0") as resp:
                resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise SpeedError(
                "Could not reach the speed-test server. Check "
                "the internet connection and try again -- "
                f"nothing was changed. ({exc})") from exc
        samples.append((time.perf_counter() - start) * 1000)
    diffs = [abs(b - a) for a, b in zip(samples, samples[1:])]
    return {"ping_ms": round(statistics.median(samples), 1),
            "jitter_ms": round(statistics.median(diffs), 1)
            if diffs else 0.0,
            "samples": len(samples)}


def measure_download(endpoint: str, *, total=DOWNLOAD_BYTES,
                     cancel=None, progress=None,
                     opener=_request) -> float:
    """Mbps downloading `total` empty bytes, live progress."""
    got = 0
    start = time.perf_counter()
    try:
        with opener(f"{endpoint}/__down?bytes={total}") as resp:
            while got < total:
                _check_cancel(cancel)
                chunk = resp.read(min(CHUNK, total - got))
                if not chunk:
                    break
                got += len(chunk)
                if progress:
                    elapsed = max(time.perf_counter() - start,
                                  0.001)
                    progress({"stage": "download",
                              "done_bytes": got,
                              "total_bytes": total,
                              "mbps": round(
                                  got * 8 / elapsed / 1e6, 1)})
    except SpeedCancelled:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise SpeedError(
            "Download test failed part-way. Nothing was "
            f"changed. ({exc})") from exc
    elapsed = time.perf_counter() - start
    if got == 0 or elapsed <= 0:
        raise SpeedError("Download test got no data. "
                         "Nothing was changed.")
    return round(got * 8 / elapsed / 1e6, 1)


class _UploadBody:
    """Zero bytes, generated on the fly, cancel + progress aware.

    urllib sends a file-like body in blocks; read() returning
    b"" ends it. Raising SpeedCancelled aborts the request.
    """

    def __init__(self, total, cancel, progress, start):
        self.remaining = total
        self.total = total
        self.cancel = cancel
        self.progress = progress
        self.start = start
        self.sent = 0

    def read(self, size=-1):
        _check_cancel(self.cancel)
        if self.remaining <= 0:
            return b""
        n = min(size if size and size > 0 else CHUNK,
                self.remaining)
        self.remaining -= n
        self.sent += n
        if self.progress:
            elapsed = max(time.perf_counter() - self.start, 0.001)
            self.progress({"stage": "upload",
                           "done_bytes": self.sent,
                           "total_bytes": self.total,
                           "mbps": round(
                               self.sent * 8 / elapsed / 1e6, 1)})
        return b"\0" * n

    def __len__(self):
        return self.total


def measure_upload(endpoint: str, *, total=UPLOAD_BYTES,
                   cancel=None, progress=None,
                   opener=_request) -> float:
    start = time.perf_counter()
    body = _UploadBody(total, cancel, progress, start)
    try:
        with opener(f"{endpoint}/__up", data=body) as resp:  # type: ignore[arg-type]
            resp.read()
    except SpeedCancelled:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise SpeedError(
            "Upload test failed part-way. Nothing was "
            f"changed. ({exc})") from exc
    elapsed = time.perf_counter() - start
    if elapsed <= 0:
        raise SpeedError("Upload test did not run. "
                         "Nothing was changed.")
    return round(total * 8 / elapsed / 1e6, 1)


def verdict(download_mbps: float, upload_mbps: float,
            ping_ms: float, jitter_ms: float) -> dict:
    """Plain words: gaming cares about ping/jitter, streaming
    about download. Speed alone does not fix lag."""
    if ping_ms <= 30 and jitter_ms <= 10:
        gaming = ("Good for gaming: low, steady ping. If a game "
                  "still lags, the problem is likely the game "
                  "server or evening congestion, not raw speed.")
    elif ping_ms <= 60 and jitter_ms <= 20:
        gaming = ("Playable for most games. Ping or wobble may "
                  "show in fast shooters; a cable or 5 GHz "
                  "closer to the router helps more than a "
                  "faster plan.")
    else:
        gaming = ("Lag likely in fast games: ping/wobble is "
                  "high. Try a cable, 5 GHz, or moving closer "
                  "to the router before paying for more speed.")
    if download_mbps >= 50:
        streaming = "Streaming: easy -- several 4K streams fit."
    elif download_mbps >= 25:
        streaming = "Streaming: one 4K stream fits comfortably."
    elif download_mbps >= 10:
        streaming = "Streaming: HD fits; 4K may buffer."
    else:
        streaming = ("Streaming: SD/low HD only; downloads "
                     "will feel slow.")
    if upload_mbps >= 10:
        calls = "Video calls and uploading: comfortable."
    elif upload_mbps >= 3:
        calls = "Video calls: fine; big uploads will take a while."
    else:
        calls = "Video calls may struggle; uploads will be slow."
    return {"gaming": gaming, "streaming": streaming,
            "calls": calls}


def run_speed_test(work_dir: Path | str | None = None, *,
                   endpoint: str | None = None, cancel=None,
                   progress=None, opener=_request,
                   save: bool = True) -> dict:
    """Full test: ping/jitter, download, upload. Saves history."""
    base = resolve_endpoint(endpoint)

    def emit(event):
        if progress:
            progress(event)

    emit({"stage": "ping", "done_bytes": 0, "total_bytes": 0,
          "mbps": None})
    lat = measure_latency(base, cancel=cancel, opener=opener)
    emit({"stage": "ping-done", **lat})
    down = measure_download(base, cancel=cancel,
                            progress=progress, opener=opener)
    up = measure_upload(base, cancel=cancel, progress=progress,
                        opener=opener)
    result = {
        "kind": "speed-test",
        "when": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "endpoint_host": urlparse(base).hostname,
        "download_mbps": down,
        "upload_mbps": up,
        "ping_ms": lat["ping_ms"],
        "jitter_ms": lat["jitter_ms"],
        "verdict": verdict(down, up, lat["ping_ms"],
                           lat["jitter_ms"]),
        "data_used_mb": round(
            (DOWNLOAD_BYTES + UPLOAD_BYTES) / 1e6),
        "privacy": ("Only empty test data was sent. No files, "
                    "no network name, nothing personal. The "
                    "result is saved on this PC only."),
    }
    if save and work_dir is not None:
        result["history"] = record_result(work_dir, result)
    emit({"stage": "done", "result": result})
    return result


def load_history(work_dir: Path | str) -> dict:
    path = speed_path(work_dir)
    if not path.is_file():
        return {"schema": SCHEMA_VERSION, "entries": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SpeedError(
            "Your speed-test history exists but could not be "
            "read; it was left untouched at "
            f"backups\\speed\\speed.json. ({exc})") from exc
    if not isinstance(data, dict) \
            or not isinstance(data.get("entries"), list):
        raise SpeedError(
            "Your speed-test history has an unexpected shape "
            "and was left untouched.")
    return data


def _save(work_dir: Path | str, store: dict) -> Path:
    path = speed_path(work_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=".speed-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def history_summary(entries: list[dict]) -> dict:
    """Compare latest with the median of earlier tests."""
    clean = [e for e in entries if isinstance(e, dict)
             and isinstance(e.get("download_mbps"),
                            (int, float))]
    if not clean:
        return {"count": 0, "compare": None}
    latest = clean[-1]
    earlier = clean[:-1]
    compare = None
    if len(earlier) >= 2:
        med_down = statistics.median(
            e["download_mbps"] for e in earlier)
        med_ping = statistics.median(
            e["ping_ms"] for e in earlier
            if isinstance(e.get("ping_ms"), (int, float)))
        delta = latest["download_mbps"] - med_down
        pct = (delta / med_down * 100) if med_down else 0
        if abs(pct) < 15:
            words = ("About the same as your usual "
                     f"({med_down:.0f} Mbps median, ping "
                     f"{med_ping:.0f} ms). Small changes are "
                     "normal noise.")
        elif delta > 0:
            words = (f"Faster than your usual {med_down:.0f} "
                     f"Mbps median by about {pct:.0f}%.")
        else:
            words = (f"Slower than your usual {med_down:.0f} "
                     f"Mbps median by about {abs(pct):.0f}%. "
                     "Evening congestion and other devices "
                     "are the usual causes; test again later "
                     "before blaming the plan.")
        compare = {"median_download_mbps": round(med_down, 1),
                   "median_ping_ms": round(med_ping, 1),
                   "words": words}
    return {"count": len(clean), "latest": latest,
            "compare": compare,
            "recent": clean[-5:]}


def record_result(work_dir: Path | str, result: dict) -> dict:
    store = load_history(work_dir)
    entry = {k: result[k] for k in (
        "when", "endpoint_host", "download_mbps",
        "upload_mbps", "ping_ms", "jitter_ms")}
    store["entries"] = (store["entries"] + [entry])[-MAX_ENTRIES:]
    _save(work_dir, store)
    return history_summary(store["entries"])


def format_result(result: dict) -> str:
    v = result["verdict"]
    lines = [
        f"Download: {result['download_mbps']:.1f} Mbps",
        f"Upload:   {result['upload_mbps']:.1f} Mbps",
        f"Ping:     {result['ping_ms']:.0f} ms "
        f"(wobble/jitter {result['jitter_ms']:.0f} ms)",
        "",
        v["gaming"],
        v["streaming"],
        v["calls"],
    ]
    hist = result.get("history") or {}
    compare = hist.get("compare")
    if compare:
        lines += ["", compare["words"]]
    elif hist.get("count"):
        lines += ["", f"Saved on this PC (test "
                  f"#{hist['count']}). After a few tests "
                  "WinTune compares with your usual median "
                  "instead of one snapshot."]
    lines += ["", result["privacy"],
              f"Data used: about {result['data_used_mb']} MB. "
              "One test is a snapshot; test at different "
              "times for the honest picture."]
    return "\n".join(lines)
