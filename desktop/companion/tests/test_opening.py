from pathlib import Path

import pytest
from upgrade_companion.opening import (
    Target,
    builtin_app,
    classify,
    clean_name,
    match_app,
)

HOME = Path("/home/someone")


def nothing_exists(path):
    return False


@pytest.mark.parametrize("text,url", [
    ("https://example.com/a?b=1", "https://example.com/a?b=1"),
    ("http://example.com", "http://example.com"),
    ("youtube.com", "https://youtube.com"),
    ("www.example.org/path", "https://www.example.org/path"),
    ("docs.python.org/3/library", "https://docs.python.org/3/library"),
    ("localhost:3000", "http://localhost:3000"),
    ("127.0.0.1:8000/docs", "http://127.0.0.1:8000/docs"),
    ("mailto:someone@example.com", "mailto:someone@example.com"),
    ("ms-settings:display", "ms-settings:display"),
])
def test_web_addresses(text, url):
    assert classify(text, nothing_exists, HOME) == Target("url", url)


@pytest.mark.parametrize("text", ["javascript:alert(1)", "file:///c:/windows/system32/cmd.exe", "shell:startup",
                                  "ms-msdt:/id x"])
def test_other_schemes_are_never_opened_as_addresses(text):
    assert classify(text, nothing_exists, HOME).kind == "app"


def test_file_names_are_not_websites():
    assert classify("notes.txt", nothing_exists, HOME) == Target("app", "notes.txt")
    assert classify("report.pdf", nothing_exists, HOME).kind == "app"
    assert classify("setup.exe", nothing_exists, HOME).kind == "app"


def test_existing_paths():
    exists = {r"C:\Users\me\notes.txt", r"\\server\share"}.__contains__
    assert classify(r"C:\Users\me\notes.txt", exists, HOME) == Target("path", r"C:\Users\me\notes.txt")
    assert classify(r"\\server\share", exists, HOME).kind == "path"
    assert classify(r"C:\missing\file.txt", exists, HOME).kind == "app"  # falls through to a search


def test_known_folders_and_files_in_them():
    exists = {str(HOME / "Downloads"), str(HOME / "Documents" / "notes.txt")}.__contains__
    assert classify("downloads", exists, HOME) == Target("path", str(HOME / "Downloads"))
    assert classify("the Downloads folder", exists, HOME) == Target("path", str(HOME / "Downloads"))
    assert classify("notes.txt", exists, HOME) == Target("path", str(HOME / "Documents" / "notes.txt"))
    assert classify("pictures", exists, HOME) == Target("app", "pictures")  # no such folder here


def test_app_names_are_cleaned():
    assert classify("Notepad", nothing_exists, HOME) == Target("app", "notepad")
    assert classify('"the Calculator app"', nothing_exists, HOME) == Target("app", "calculator")
    assert clean_name("  My  Spotify application ") == "spotify"


APPS = ["Notepad", "Calculator", "Word", "WordPad", "Microsoft Edge", "Google Chrome", "Visual Studio Code",
        "Excel", "Paint", "Snipping Tool", "File Explorer"]


@pytest.mark.parametrize("said,app", [
    ("notepad", "Notepad"),
    ("NOTEPAD", "Notepad"),
    ("the calculator app", "Calculator"),
    ("word", "Word"),                  # exact, not WordPad
    ("wordpad", "WordPad"),
    ("edge", "Microsoft Edge"),        # a whole word of a longer name
    ("chrome", "Google Chrome"),
    ("visual studio", "Visual Studio Code"),
    ("calculater", "Calculator"),      # a spelling slip
    ("explorer", "File Explorer"),
])
def test_match_app(said, app):
    assert match_app(said, APPS) == app


@pytest.mark.parametrize("said", ["photoshop", "pad", "", "x"])
def test_match_app_no_match(said):
    assert match_app(said, APPS) is None


def test_match_prefers_the_shortest_name_that_starts_with_it():
    assert match_app("visual studio", ["Visual Studio Installer", "Visual Studio 2022", "Blend for Visual Studio"]) \
        == "Visual Studio 2022"


def test_builtin_apps():
    assert builtin_app("Calculator") == "calc.exe"
    assert builtin_app("the settings app") == "ms-settings:"
    assert builtin_app("task manager") == "taskmgr.exe"
    assert builtin_app("minecraft") is None
