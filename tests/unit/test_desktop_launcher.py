"""The desktop launcher's choice of Live companion: the native program when it
is installed, the Python one otherwise."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).resolve().parents[2] / "desktop" / "launcher" / "upgrade_desktop.py"


@pytest.fixture(scope="module")
def launcher():
    spec = importlib.util.spec_from_file_location("upgrade_desktop_under_test", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_companion_installed_starts_nothing(launcher, tmp_path):
    assert launcher.companion_command(tmp_path) is None


def test_the_native_program_is_preferred_and_python_is_the_fallback(launcher, tmp_path):
    (tmp_path / "upgrade_companion").mkdir()
    assert launcher.companion_command(tmp_path)[1:] == ["-m", "upgrade_companion"]
    (tmp_path / "upgrade.exe").write_bytes(b"MZ")
    assert launcher.companion_command(tmp_path) == [str(tmp_path / "upgrade.exe"), "companion"]


def test_the_choice_can_be_forced_or_turned_off(launcher, tmp_path):
    (tmp_path / "upgrade_companion").mkdir()
    (tmp_path / "upgrade.exe").write_bytes(b"MZ")
    assert launcher.companion_command(tmp_path, "python")[1:] == ["-m", "upgrade_companion"]
    assert launcher.companion_command(tmp_path, " Native ") == [str(tmp_path / "upgrade.exe"), "companion"]
    assert launcher.companion_command(tmp_path, "off") is None
    (tmp_path / "upgrade.exe").unlink()
    assert launcher.companion_command(tmp_path, "native") is None  # asked for, but not installed
