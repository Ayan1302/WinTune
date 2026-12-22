"""Opt-in update check: is a newer WinTune release published? (v1.22.0)

This is WinTune's only outbound network call, and it is deliberately
boring:

* It runs **only** when the user asks: the dashboard's "Check for
  updates" button (or the automatic check they explicitly ticked),
  or ``python -m wintune_next check-update``. Nothing here runs on
  import, on audit, or on dashboard load by itself.
* It asks GitHub one question -- the latest published release of
  ``Ayan1302/WinTune`` -- with no token, no account, and nothing
  about this PC in the request (the User-Agent carries only the
  WinTune version, which is also how the user can see what was
  sent). GitHub necessarily sees the connecting IP address, like
  any website; the dashboard says so before the button is clicked.
* The answer is cached on this PC for 24 hours
  (``backups/update-check/cache.json``) so repeat clicks do not
  re-ask GitHub (unauthenticated GitHub API limit: 60/hour/IP).
* Offline / rate-limited / garbled answers are calm states, never
  errors that block anything. A stale cache is labelled stale.
* It **never downloads or installs anything**. The most it produces
  is a banner linking to the release page; downloading, verifying
  the SHA256 and replacing the exe stay manual, reviewed steps.
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

REPO = "Ayan1302/WinTune"
LATEST_RELEASE_API = (
    f"https://api.github.com/repos/{REPO}/releases/latest")
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
_RELEASE_URL_PREFIX = f"https://github.com/{REPO}/releases/"
CACHE_TTL_SECONDS = 24 * 60 * 60
_TIMEOUT_SECONDS = 5
_MAX_RESPONSE_BYTES = 256 * 1024

_VERSION_RE = re.compile(
    r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?"
    r"(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def parse_version(text: object) -> tuple | None:
    """Parse ``v1.22.0`` / ``1.22`` / ``1.22.0-rc.1`` for comparison.

    Returns a comparable tuple, or None for anything unparseable --
    an unparseable version is never treated as newer. Numeric parts
    compare numerically (1.10 > 1.9); a release outranks its own
    pre-releases (1.22.0 > 1.22.0-rc.1, semver-style); build
    metadata after ``+`` is ignored.
    """
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.match(text.strip())
    if not match:
        return None
    numbers = tuple(int(p) if p is not None else 0
                    for p in match.groups()[:4])
    prerelease = match.group(5)
    if prerelease is None:
        # A plain release sorts after every pre-release of itself.
        return numbers + (1, ())
    parts = []
    for piece in prerelease.split("."):
        if piece == "":
            return None
        # Numeric identifiers sort before alphanumeric ones and
        # compare numerically (semver rule).
        parts.append((0, int(piece), "") if piece.isdigit()
                     else (1, 0, piece))
    return numbers + (0, tuple(parts))


def compare_versions(a: object, b: object) -> int | None:
    """-1 / 0 / 1 comparing a to b, or None if either is invalid."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None or pb is None:
        return None
    return (pa > pb) - (pa < pb)


def is_newer(candidate: object, current: object) -> bool:
    """True only when candidate is provably newer than current."""
    return compare_versions(candidate, current) == 1


def _valid_published_at(value: object) -> str | None:
    """A real ISO-8601 timestamp with timezone, or None.

    ``published_at`` is displayed and cached, so an arbitrary
    string from a garbled/poisoned payload or cache file must not
    ride through verbatim. Format only: a future date is GitHub's
    business (and test fixtures use one), a non-date is not.
    """
    if not isinstance(value, str) or not 10 <= len(value) <= 64:
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or not 2000 <= parsed.year <= 2100:
        return None
    return text


def parse_release_payload(payload: object) -> dict | None:
    """Extract {version, tag, url, published_at} from GitHub JSON.

    Drafts, pre-releases, unparseable tags and URLs that do not
    point at this repo's own release pages are refused -- the
    banner link must never be attacker- or accident-controlled.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("draft") or payload.get("prerelease"):
        return None
    tag = payload.get("tag_name")
    if parse_version(tag) is None:
        return None
    url = payload.get("html_url")
    if not (isinstance(url, str)
            and url.startswith(_RELEASE_URL_PREFIX)):
        url = RELEASES_PAGE
    return {
        "version": str(tag).lstrip("vV"),
        "tag": str(tag),
        "url": url,
        "published_at": _valid_published_at(
            payload.get("published_at")),
    }


def fetch_latest_release(opener=None, timeout=_TIMEOUT_SECONDS):
    """One GET to GitHub's latest-release endpoint. Raises on failure.

    ``opener`` is injectable so tests mock the network; production
    uses urllib with a fixed URL -- there is no parameter anywhere
    that could point this at a different host or repo.
    """
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"WinTune/{__version__} update-check",
            "X-GitHub-Api-Version": "2022-11-28",
        })
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=timeout) as response:
        body = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(body) > _MAX_RESPONSE_BYTES:
        raise ValueError("release response unexpectedly large")
    return json.loads(body.decode("utf-8"))


def cache_path(work_dir: Path) -> Path:
    return Path(work_dir) / "backups" / "update-check" / "cache.json"


# Clock-skew allowance for a cache stamped moments "in the future"
# by a clock correction; beyond this the stamp is poisoned/corrupt.
_CACHE_FUTURE_SKEW_SECONDS = 300


def _read_cache(path: Path,
                now_epoch: float | None = None) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if parse_version(data.get("version")) is None:
        return None
    epoch = data.get("checked_at_epoch")
    if isinstance(epoch, bool) \
            or not isinstance(epoch, (int, float)) \
            or not math.isfinite(epoch) or epoch <= 0:
        return None
    now = time.time() if now_epoch is None else now_epoch
    if epoch > now + _CACHE_FUTURE_SKEW_SECONDS:
        # A future stamp would make ``now - epoch`` negative and
        # the cache "fresh" for years, silently suppressing every
        # update check. Reject it and ask GitHub again instead.
        return None
    url = data.get("url")
    if not (isinstance(url, str)
            and url.startswith(_RELEASE_URL_PREFIX)):
        data["url"] = RELEASES_PAGE
    data["published_at"] = _valid_published_at(
        data.get("published_at"))
    return data


def _write_cache(path: Path, release: dict, now_epoch: float) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            **release,
            "checked_at_epoch": now_epoch,
            "checked_at": datetime.fromtimestamp(
                now_epoch, tz=timezone.utc).isoformat(
                    timespec="seconds"),
        }, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass  # a cache we cannot write must never break the check


def _result(current: str, release: dict | None, *, status: str,
            cached: bool, stale: bool, message: str) -> dict:
    latest = release["version"] if release else None
    return {
        "ok": True,
        "status": status,
        "current_version": current,
        "latest_version": latest,
        "update_available": bool(
            release and is_newer(latest, current)),
        "release_url": release["url"] if release else RELEASES_PAGE,
        "published_at": release.get("published_at")
        if release else None,
        "cached": cached,
        "stale": stale,
        "message": message,
        "privacy": (
            "This check asked GitHub only for WinTune's latest "
            "release number. Nothing about your PC was sent; "
            "GitHub sees your IP address, like any website. "
            "WinTune never downloads or installs updates itself."),
    }


def check_for_update(current: str | None = None,
                     work_dir: Path | None = None,
                     fetcher=None, now_epoch: float | None = None,
                     force: bool = False,
                     cache_file: Path | None = None) -> dict:
    """Answer "is a newer release published?" calmly, cache-first.

    ``fetcher`` returns the raw GitHub payload (mocked in tests);
    the default performs the single real GET. Every failure mode
    returns a result dict -- this function does not raise for
    network problems.
    """
    current = current or __version__
    now = time.time() if now_epoch is None else now_epoch
    path = cache_file or (cache_path(work_dir) if work_dir else None)
    cached = _read_cache(path, now_epoch=now) if path else None
    if cached and not force and \
            now - cached["checked_at_epoch"] < CACHE_TTL_SECONDS:
        return _verdict(current, cached, cached=True, stale=False)
    try:
        payload = (fetcher or fetch_latest_release)()
        release = parse_release_payload(payload)
        if release is None:
            raise ValueError("unrecognised release response")
    except Exception:
        # Offline, rate-limited, DNS, TLS, garbled JSON: all the
        # same calm answer. A stale cache still informs, labelled.
        if cached:
            return _verdict(
                current, cached, cached=True, stale=True,
                prefix="Couldn't reach GitHub just now, so this "
                       "is the last answer WinTune saved on this "
                       "PC. ")
        return _result(
            current, None, status="offline", cached=False,
            stale=False,
            message="Couldn't check for updates -- you may be "
                    "offline, or GitHub may be busy. Nothing was "
                    "changed; try again later, or look at the "
                    "releases page yourself.")
    if path:
        _write_cache(path, release, now)
    return _verdict(current, release, cached=False, stale=False)


def _verdict(current: str, release: dict, *, cached: bool,
             stale: bool, prefix: str = "") -> dict:
    latest = release["version"]
    order = compare_versions(latest, current)
    if order == 1:
        status = "update-available"
        message = (
            f"New version available: WinTune {latest} "
            f"(you have {current}). Open the release page to read "
            "what changed and download it yourself -- WinTune "
            "never downloads or installs updates on its own. "
            "Verify the SHA256 checksum before running it.")
    elif order == 0:
        status = "up-to-date"
        message = (f"You're up to date: WinTune {current} is the "
                   "latest published release.")
    elif order == -1:
        status = "ahead"
        message = (
            f"You're ahead of the latest published release "
            f"({latest}); this copy is {current}. That is normal "
            "for a build that has not been tagged/published yet.")
    else:
        status = "unknown"
        message = ("WinTune couldn't make sense of the version "
                   "numbers, so it is not claiming an update. "
                   "The releases page has the honest answer.")
    return _result(current, release, status=status, cached=cached,
                   stale=stale, message=prefix + message)


def format_result(result: dict) -> str:
    lines = [result["message"],
             f"Current: {result['current_version']}  "
             f"Latest published: "
             f"{result['latest_version'] or 'unknown'}",
             f"Releases: {result['release_url']}"]
    if result.get("cached"):
        lines.append("Answer reused from the on-PC cache "
                     "(checked within the last 24 hours"
                     + (", now stale" if result.get("stale")
                        else "") + "); no network call was made"
                     if not result.get("stale") else
                     "Answer is the stale on-PC cache; the fresh "
                     "check could not reach GitHub.")
    lines.append(result["privacy"])
    return "\n".join(lines)
