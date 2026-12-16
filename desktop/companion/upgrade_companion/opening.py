"""Working out what `open "name"` means: a web address, a file or folder, or an app.

Pure logic (the file-system check and the app index are passed in), tested on any OS.
"""

from __future__ import annotations

import difflib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Only these may be handed to the shell as an address.
ALLOWED_SCHEMES = ("http://", "https://", "mailto:", "ms-settings:")

# "notes.txt" is a file, not the site notes.txt.
FILE_EXTENSIONS = frozenset(
    ["txt", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "pdf", "csv", "json", "xml", "yaml", "yml", "md", "log", "ini", "cfg", "conf", "bat", "cmd", "ps1", "exe", "msi", "lnk", "png", "jpg", "jpeg", "gif", "bmp", "svg", "webp", "ico", "mp3", "wav", "flac", "mp4", "mkv", "mov", "avi", "zip", "rar", "7z", "tar", "gz", "py", "js", "ts", "html", "htm", "css", "c", "h", "cpp", "cs", "java", "go", "rs", "rb", "php", "sh", "sql", "db", "bak", "tmp", "rtf", "odt", "ods", "epub"]
)
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,24})(?::\d{1,5})?(?:[/?#]\S*)?$", re.IGNORECASE)
_LOCAL_ADDRESS = re.compile(r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?:[/?#]\S*)?$", re.IGNORECASE)
_PATHLIKE = re.compile(r"^(?:[a-z]:[\\/]|\\\\|~|%\w+%|\.{1,2}[\\/])|[\\]", re.IGNORECASE)

# Folders people name out loud -> folder under the user's profile.
KNOWN_FOLDERS = {
    "desktop": "Desktop", "documents": "Documents", "my documents": "Documents", "downloads": "Downloads",
    "pictures": "Pictures", "photos": "Pictures", "music": "Music", "videos": "Videos",
}

# Apps every Windows has, by the names people use -> what to launch.
# Used when the Start menu index has no match (or could not be read).
BUILTIN_APPS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "command prompt": "cmd.exe", "cmd": "cmd.exe", "powershell": "powershell.exe", "terminal": "wt.exe",
    "task manager": "taskmgr.exe", "control panel": "control.exe", "settings": "ms-settings:",
    "snipping tool": "snippingtool.exe", "wordpad": "write.exe", "registry editor": "regedit.exe",
    "edge": "msedge.exe", "microsoft edge": "msedge.exe", "chrome": "chrome.exe", "google chrome": "chrome.exe",
    "firefox": "firefox.exe", "word": "winword.exe", "excel": "excel.exe", "powerpoint": "powerpnt.exe",
    "outlook": "outlook.exe", "onenote": "onenote.exe", "teams": "ms-teams.exe", "vs code": "code",
    "visual studio code": "code", "spotify": "spotify.exe",
}

_FILLER = re.compile(r"^(?:the|my|an?)\s+|\s+(?:app|application|program|folder|window)$", re.IGNORECASE)


@dataclass(frozen=True)
class Target:
    kind: str   # "url", "path" or "app"
    value: str  # the address, the path, or the app name to look up


def clean_name(name: str) -> str:
    """"the Calculator app" -> "calculator"."""
    out = re.sub(r"\s+", " ", name.strip().strip("\"'").strip()).casefold()
    previous = None
    while out != previous:
        previous, out = out, _FILLER.sub("", out).strip()
    return out


def classify(target: str, exists: Callable[[str], bool] = os.path.exists, home: Path | None = None) -> Target:
    """Decide what a spoken or typed target is. Order: an address with a scheme,
    an existing path, a bare domain, a well-known folder or a file in one, else an app."""
    text = target.strip().strip("\"'").strip()
    lowered = text.lower()
    if _LOCAL_ADDRESS.match(text):  # localhost:3000, 127.0.0.1:8000/docs
        return Target("url", "http://" + text)
    if re.match(r"^[a-z][a-z0-9+.-]+:", lowered):  # two letters or more: "c:" is a drive
        # Something with a scheme. Only safe ones are opened; the rest is treated as an app name.
        if lowered.startswith(ALLOWED_SCHEMES):
            return Target("url", text)
        return Target("app", clean_name(text))
    if _PATHLIKE.search(text):
        expanded = os.path.expandvars(os.path.expanduser(text))
        if exists(expanded):
            return Target("path", expanded)
    if lowered.startswith("www.") and " " not in text:
        return Target("url", "https://" + text)
    domain = _DOMAIN.match(text)
    if domain and domain.group(1).lower() not in FILE_EXTENSIONS:
        return Target("url", "https://" + text)
    home = home or Path.home()
    name = clean_name(text)
    if name in KNOWN_FOLDERS and exists(str(home / KNOWN_FOLDERS[name])):
        return Target("path", str(home / KNOWN_FOLDERS[name]))
    if "." in text and "/" not in text:  # "notes.txt": look where people keep files
        for folder in ("Desktop", "Documents", "Downloads"):
            candidate = home / folder / text
            if exists(str(candidate)):
                return Target("path", str(candidate))
    return Target("app", name)


def match_app(name: str, names: list[str], cutoff: float = 0.78) -> str | None:
    """The entry of `names` (app display names) that `name` most likely means, or None.

    Exact match first, then a name that starts with it or contains it as whole
    words ("word" -> "Word 2021", not "WordPad"... which only a longer query
    matches), then a close spelling ("calculater").
    """
    wanted = clean_name(name)
    if not wanted:
        return None
    cleaned = {}
    for original in names:
        cleaned.setdefault(clean_name(original), original)
    if wanted in cleaned:
        return cleaned[wanted]
    words = re.compile(rf"(?<!\w){re.escape(wanted)}(?!\w)")
    partial = [c for c in cleaned if words.search(c)]
    if partial:
        # Prefer names that start with the query, then the shortest (least extra words).
        partial.sort(key=lambda c: (not c.startswith(wanted), len(c), c))
        return cleaned[partial[0]]
    close = difflib.get_close_matches(wanted, list(cleaned), n=1, cutoff=cutoff)
    return cleaned[close[0]] if close else None


def builtin_app(name: str) -> str | None:
    """What to launch for a built-in Windows app name, if it is one."""
    wanted = clean_name(name)
    if wanted in BUILTIN_APPS:
        return BUILTIN_APPS[wanted]
    close = difflib.get_close_matches(wanted, list(BUILTIN_APPS), n=1, cutoff=0.85)
    return BUILTIN_APPS[close[0]] if close else None
