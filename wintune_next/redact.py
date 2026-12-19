"""Privacy redaction for shareable reports.

WinTune's data is personal: usernames inside paths, computer names, app
lists that reveal what someone runs. Today the only way to share a problem
("why is my boot slow?") is to paste raw logs. This module scrubs the
identifying bits while keeping every number that matters for diagnosis.

Redaction is conservative and one-way: it replaces, never encodes.
"""
from __future__ import annotations

import re

# C:\Users\<name>\... and /home/<name>/... style paths
_WIN_USER = re.compile(r"(?i)([a-z]:\\users\\)[^\\/\s\"']+")
_UNIX_USER = re.compile(r"(/(?:home|Users)/)[^/\s\"']+")
# UNC paths \\MACHINE\share
_UNC = re.compile(r"\\\\[^\\\s\"']+")
# Bare user-profile env expansions that survived into logs
_PROFILE = re.compile(r"(?i)%userprofile%|%localappdata%|%appdata%")
# email addresses
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
# Windows SIDs
_SID = re.compile(r"S-1-5-21-[\d-]+")


def redact_text(text: str, usernames: list[str] | None = None,
                computer_names: list[str] | None = None) -> str:
    """Scrub paths, usernames, machine names, emails and SIDs from text."""
    if not text:
        return text
    out = _WIN_USER.sub(r"\1<user>", text)
    out = _UNIX_USER.sub(r"\1<user>", out)
    out = _UNC.sub(r"\\\\<computer>", out)
    out = _PROFILE.sub("<profile>", out)
    out = _EMAIL.sub("<email>", out)
    out = _SID.sub("<sid>", out)
    for name in usernames or []:
        if name:
            out = re.sub(re.escape(name), "<user>", out, flags=re.IGNORECASE)
    for name in computer_names or []:
        if name:
            out = re.sub(re.escape(name), "<computer>", out, flags=re.IGNORECASE)
    return out


def redact_obj(obj, usernames: list[str] | None = None,
               computer_names: list[str] | None = None):
    """Deep-redact every string in a JSON-like structure. Returns a copy."""
    if isinstance(obj, str):
        return redact_text(obj, usernames, computer_names)
    if isinstance(obj, list):
        return [redact_obj(v, usernames, computer_names) for v in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v, usernames, computer_names) for k, v in obj.items()}
    return obj
