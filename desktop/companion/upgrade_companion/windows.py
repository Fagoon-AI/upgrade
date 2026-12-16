"""The real computer: UI Automation to see the active window, SendInput and
UI Automation patterns to act on it. Windows only; import it lazily.

Not yet run on a real Windows machine: `python -m upgrade_companion doctor`
checks each part.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .desktop import DesktopError
from .keys import VK_RETURN, VK_WIN, KeyError_, parse_keys
from .opening import builtin_app, classify, match_app
from .sendinput import Input

log = logging.getLogger("companion.windows")

MAX_ELEMENTS = 120
MAX_NAME, MAX_VALUE = 120, 200
SETTLE_MAX, SETTLE_STEP, SETTLE_MIN = 1.2, 0.1, 0.25
PRESS_TIMEOUT = 2.0  # a button that opens a dialog can block until the dialog closes

# UI Automation ids (UIAutomationClient.h); fixed numbers, so no generated names are needed.
UIA_BoundingRectangle, UIA_ControlType, UIA_Name = 30001, 30003, 30005
UIA_HasKeyboardFocus, UIA_IsEnabled, UIA_IsPassword, UIA_IsOffscreen = 30008, 30010, 30019, 30022
UIA_ValueValue = 30045
PATTERN_INVOKE, PATTERN_VALUE, PATTERN_EXPAND = 10000, 10002, 10005
PATTERN_SELECTION_ITEM, PATTERN_TOGGLE, PATTERN_LEGACY = 10010, 10015, 10018
TREESCOPE_DESCENDANTS = 4
CLSID_CUIAutomation = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"

ROLES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link",
    50007: "list item", 50009: "menu", 50011: "menu item", 50013: "radio button", 50015: "slider",
    50016: "spinner", 50019: "tab item", 50020: "text", 50024: "tree item", 50029: "data item",
    50030: "document", 50031: "split button",
}
TEXT_ROLES = {"text"}
EDIT_ROLES = {"edit", "document", "combobox", "spinner"}
SHORT_LIST = 40  # text labels are only included when the window has fewer controls than this
MAX_LABELS = 20

_CREATE_NO_WINDOW = 0x08000000


def element_dict(ident: int, role: str, name: str, value: str, enabled: bool, focused: bool, password: bool) -> dict:
    return {
        "id": ident, "role": role, "name": name[:MAX_NAME],
        "value": "" if password else value[:MAX_VALUE],
        "enabled": bool(enabled), "focused": bool(focused), "password": bool(password),
    }


def choose_elements(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick what to show the brain from everything on screen (pure: tested anywhere).

    `raw` items: {"role", "name", "value", "enabled", "focused", "password", "width", "height", ...}.
    Keeps interactive controls that have a name (edits may be unnamed), adds
    text labels only when the window is small, and caps the list. The order
    on screen is kept; when the cap bites, the focused control and edits win.
    """
    controls, labels = [], []
    for item in raw:
        role, name = item.get("role"), (item.get("name") or "").strip()
        if not role or item.get("width", 1) <= 0 or item.get("height", 1) <= 0:
            continue
        if role in TEXT_ROLES:
            if name:
                labels.append(item)
        elif name or role in EDIT_ROLES:
            controls.append(item)
    if len(controls) > MAX_ELEMENTS:
        must = [c for c in controls if c.get("focused") or c["role"] in EDIT_ROLES][:MAX_ELEMENTS]
        keep = {id(c) for c in must}
        for c in controls:
            if len(keep) >= MAX_ELEMENTS:
                break
            keep.add(id(c))
        controls = [c for c in controls if id(c) in keep]
    chosen = set(map(id, controls))
    if len(controls) < SHORT_LIST:
        chosen |= set(map(id, labels[:MAX_LABELS]))
    return [item for item in raw if id(item) in chosen]


class WindowsDesktop:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsDesktop needs Windows")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self._prototypes()
        self._dpi_aware()
        self.input = Input()
        self._com = threading.local()
        self._uia: Any = None
        self._mod: Any = None
        self._cache_request: Any = None
        self._condition: Any = None
        self._elements: dict[int, Any] = {}
        self._roles: dict[int, str] = {}
        self._names: dict[int, str] = {}
        self._apps: dict[str, tuple[str, str]] | None = None  # display name -> ("aumid"|"lnk", value)
        self._apps_lock = threading.Lock()
        threading.Thread(target=self._index_apps, daemon=True, name="app-index").start()

    # -- Win32 plumbing -----------------------------------------------------
    def _prototypes(self) -> None:
        from ctypes import wintypes

        u, k = self._user32, self._kernel32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    def _dpi_aware(self) -> None:
        """Per-monitor DPI awareness, so UI Automation rectangles and SendInput
        coordinates are the same physical pixels at any display scaling."""
        try:
            fn = self._user32.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int
            if fn(ctypes.c_void_p(-4)):
                return
        except Exception:  # noqa: BLE001 - older Windows
            pass
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            log.debug("DPI awareness not set: %s", e)

    def foreground(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)

    def window_title(self, hwnd: int) -> str:
        if not hwnd:
            return ""
        length = self._user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 2)
        self._user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value

    def window_app(self, hwnd: int) -> str:
        from ctypes import wintypes

        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self._kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return os.path.basename(buffer.value).lower()
            return ""
        finally:
            self._kernel32.CloseHandle(handle)

    # -- UI Automation ------------------------------------------------------
    def _ensure_com(self) -> None:
        """COM on this thread (multithreaded apartment) and the UI Automation objects."""
        if "comtypes" not in sys.modules:
            sys.coinit_flags = 0  # type: ignore[attr-defined]  # before comtypes is imported: MTA
        import comtypes
        import comtypes.client

        if not getattr(self._com, "ready", False):
            try:
                comtypes.CoInitializeEx(0)  # COINIT_MULTITHREADED; an error means already initialised
            except OSError:
                pass
            self._com.ready = True
        if self._uia is None:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as mod  # type: ignore[import-not-found]

            self._mod = mod
            self._uia = comtypes.client.CreateObject(CLSID_CUIAutomation, interface=mod.IUIAutomation)
            request = self._uia.CreateCacheRequest()
            for prop in (UIA_Name, UIA_ControlType, UIA_IsEnabled, UIA_HasKeyboardFocus, UIA_IsPassword,
                         UIA_BoundingRectangle, UIA_ValueValue):
                request.AddProperty(prop)
            self._cache_request = request
            self._condition = self._uia.CreateAndCondition(
                self._uia.ControlViewCondition, self._uia.CreatePropertyCondition(UIA_IsOffscreen, False))

    @staticmethod
    def _read(element: Any, cached: bool) -> dict[str, Any] | None:
        """One element's properties; None when it has gone away or is of no use."""
        prefix = "Cached" if cached else "Current"
        try:
            role = ROLES.get(int(getattr(element, prefix + "ControlType")))
            if role is None:
                return None
            rect = getattr(element, prefix + "BoundingRectangle")
            item: dict[str, Any] = {
                "role": role,
                "name": str(getattr(element, prefix + "Name") or ""),
                "enabled": bool(getattr(element, prefix + "IsEnabled")),
                "focused": bool(getattr(element, prefix + "HasKeyboardFocus")),
                "password": bool(getattr(element, prefix + "IsPassword")),
                "left": rect.left, "top": rect.top,
                "width": rect.right - rect.left, "height": rect.bottom - rect.top,
                "value": "",
                "element": element,
            }
        except Exception:  # noqa: BLE001 - elements vanish while we read them
            return None
        if role in EDIT_ROLES or role == "slider":
            try:
                getter = element.GetCachedPropertyValue if cached else element.GetCurrentPropertyValue
                value = getter(UIA_ValueValue)
                item["value"] = value if isinstance(value, str) else ""
            except Exception:  # noqa: BLE001
                pass
        return item

    def _scan(self, hwnd: int) -> list[dict[str, Any]]:
        root = self._uia.ElementFromHandle(hwnd)
        try:
            found = root.FindAllBuildCache(TREESCOPE_DESCENDANTS, self._condition, self._cache_request)
            cached = True
        except Exception as e:  # noqa: BLE001 - some apps fail the cached query
            log.debug("cached scan failed (%s); reading live", e)
            found = root.FindAll(TREESCOPE_DESCENDANTS, self._condition)
            cached = False
        if not found:
            return []
        items = []
        # Without the cache every property is a call into the other app: stop early.
        limit = int(found.Length) if cached else min(int(found.Length), MAX_ELEMENTS * 4)
        for i in range(limit):
            try:
                item = self._read(found.GetElement(i), cached)
            except Exception:  # noqa: BLE001
                item = None
            if item:
                items.append(item)
        return items

    def observe(self) -> dict[str, Any]:
        self._ensure_com()
        hwnd = self.foreground()
        screen: dict[str, Any] = {"window": self.window_title(hwnd), "app": self.window_app(hwnd), "elements": []}
        self._elements, self._roles, self._names = {}, {}, {}
        if not hwnd:
            return screen
        try:
            raw = self._scan(hwnd)
        except Exception as e:  # noqa: BLE001 - e.g. a window we may not inspect (runs as administrator)
            log.warning("could not read the window %r: %s", screen["window"], e)
            return screen
        for ident, item in enumerate(choose_elements(raw), start=1):
            self._elements[ident] = item["element"]
            self._roles[ident] = item["role"]
            self._names[ident] = item["name"]
            screen["elements"].append(element_dict(
                ident, item["role"], item["name"], item["value"], item["enabled"], item["focused"],
                item["password"]))
        return screen

    def find(self, name: str) -> int | None:
        wanted = name.strip().casefold()
        if not wanted:
            return None
        return next((i for i, n in self._names.items() if n.strip().casefold() == wanted), None)

    def _element(self, element: int) -> Any:
        try:
            return self._elements[int(element)]
        except (KeyError, TypeError, ValueError):
            raise DesktopError("That control is no longer on the screen.") from None

    def _pattern(self, element: Any, pattern_id: int, interface: str) -> Any:
        """The element's pattern interface, or None when it does not support it."""
        try:
            unknown = element.GetCurrentPattern(pattern_id)
            if not unknown:
                return None
            return unknown.QueryInterface(getattr(self._mod, interface))
        except Exception:  # noqa: BLE001
            return None

    def _centre(self, element: Any) -> tuple[float, float]:
        try:
            point, ok = element.GetClickablePoint()
            if ok:
                return float(point.x), float(point.y)
        except Exception:  # noqa: BLE001
            pass
        try:
            rect = element.CurrentBoundingRectangle
        except Exception:  # noqa: BLE001
            rect = element.CachedBoundingRectangle
        if rect.right <= rect.left or rect.bottom <= rect.top:
            raise DesktopError("That control is not visible on the screen.")
        return (rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2

    def _click(self, element: Any) -> None:
        self.input.click(*self._centre(element))

    def _bounded(self, action: Callable[[], None], seconds: float = PRESS_TIMEOUT) -> None:
        """Run a UI Automation action that may block (a button that opens a modal
        dialog returns only when the dialog closes). Still running after
        `seconds` counts as done."""
        failure: list[BaseException] = []

        def run() -> None:
            import comtypes

            try:
                comtypes.CoInitializeEx(0)
            except OSError:
                pass
            try:
                action()
            except BaseException as e:  # noqa: BLE001 - reported to the caller below
                failure.append(e)

        thread = threading.Thread(target=run, daemon=True, name="uia-action")
        thread.start()
        thread.join(seconds)
        if failure:
            error = failure[0]
            raise error if isinstance(error, DesktopError) else DesktopError(f"Windows could not do that: {error}")

    def press(self, element: int) -> None:
        self._ensure_com()
        target = self._element(element)
        role = self._roles.get(int(element), "")

        def act() -> None:
            if role in ("edit", "document"):  # pressing a text box means: put the cursor in it
                try:
                    target.SetFocus()
                except Exception:  # noqa: BLE001
                    pass
                self._click(target)
                return
            steps: list[tuple[int, str, Callable[[Any], None]]] = [
                (PATTERN_INVOKE, "IUIAutomationInvokePattern", lambda p: p.Invoke()),
                (PATTERN_SELECTION_ITEM, "IUIAutomationSelectionItemPattern", lambda p: p.Select()),
                (PATTERN_TOGGLE, "IUIAutomationTogglePattern", lambda p: p.Toggle()),
                (PATTERN_EXPAND, "IUIAutomationExpandCollapsePattern", self._expand),
                (PATTERN_LEGACY, "IUIAutomationLegacyIAccessiblePattern", lambda p: p.DoDefaultAction()),
            ]
            for pattern_id, interface, use in steps:
                pattern = self._pattern(target, pattern_id, interface)
                if pattern is None:
                    continue
                try:
                    use(pattern)
                    return
                except Exception as e:  # noqa: BLE001 - try the next way
                    log.debug("press via %s failed: %s", interface, e)
            self._click(target)

        self._bounded(act)

    @staticmethod
    def _expand(pattern: Any) -> None:
        state = int(pattern.CurrentExpandCollapseState)
        if state == 3:  # a leaf: nothing to expand
            raise RuntimeError("leaf node")
        if state == 1:
            pattern.Collapse()
        else:
            pattern.Expand()

    def type_text(self, element: int | None, text: str) -> None:
        if element is None:
            self.input.text(text)
            return
        self._ensure_com()
        target = self._element(element)
        role = self._roles.get(int(element), "")
        single_line = role in ("edit", "combobox", "spinner") and "\n" not in text and "\t" not in text

        def act() -> None:
            try:
                target.SetFocus()
            except Exception:  # noqa: BLE001
                pass
            if single_line:
                value = self._pattern(target, PATTERN_VALUE, "IUIAutomationValuePattern")
                try:
                    if value is not None and not value.CurrentIsReadOnly:
                        value.SetValue(text)
                        if str(value.CurrentValue) == text:
                            return
                except Exception as e:  # noqa: BLE001 - fall back to the keyboard
                    log.debug("SetValue failed: %s", e)
            self._click(target)
            time.sleep(0.08)
            if single_line:  # replace what the field held, as SetValue would
                self.input.chord(parse_keys("ctrl+a")[0])
                time.sleep(0.03)
            self.input.text(text)

        self._bounded(act, seconds=max(PRESS_TIMEOUT, 2.0 + len(text) / 200))

    def key(self, keys: str) -> None:
        try:
            chords = parse_keys(keys)
        except KeyError_ as e:
            raise DesktopError(str(e)) from None
        for i, chord in enumerate(chords):
            if i:
                time.sleep(0.12)
            self.input.chord(chord)

    def scroll(self, direction: str, amount: int) -> None:
        from ctypes import wintypes

        hwnd = self.foreground()
        if hwnd:  # the wheel goes to the window under the pointer
            rect = wintypes.RECT()
            if self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                self.input.move((rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2)
                time.sleep(0.03)
        notches = max(1, min(int(amount or 3), 30))
        self.input.wheel(notches if direction == "up" else -notches)

    # -- opening things -----------------------------------------------------
    def _index_apps(self) -> None:
        """Installed apps by display name: the Start menu list, plus shortcut files."""
        apps: dict[str, tuple[str, str]] = {}
        try:
            out = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, timeout=30, creationflags=_CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
            ).stdout.decode("utf-8", "replace").strip()
            listed = json.loads(out) if out else []
            for entry in listed if isinstance(listed, list) else [listed]:
                name, app_id = entry.get("Name"), entry.get("AppID")
                if name and app_id:
                    apps.setdefault(str(name), ("aumid", str(app_id)))
        except Exception as e:  # noqa: BLE001 - PowerShell missing or blocked: shortcuts still work
            log.info("Start menu list unavailable: %s", e)
        for base in (os.environ.get("ProgramData"), os.environ.get("APPDATA")):
            if not base:
                continue
            folder = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            try:
                for shortcut in folder.rglob("*.lnk"):
                    if not shortcut.stem.lower().startswith(("uninstall", "remove ")):
                        apps.setdefault(shortcut.stem, ("lnk", str(shortcut)))
            except OSError as e:
                log.debug("could not list %s: %s", folder, e)
        with self._apps_lock:
            self._apps = apps
        log.info("indexed %d installed apps", len(apps))

    def apps(self, wait: float = 5.0) -> dict[str, tuple[str, str]]:
        deadline = time.monotonic() + wait
        while self._apps is None and time.monotonic() < deadline:
            time.sleep(0.1)
        return self._apps or {}

    def open(self, target: str) -> None:
        if not target or not target.strip():
            raise DesktopError("Nothing to open.")
        what = classify(target)
        try:
            if what.kind in ("url", "path"):
                os.startfile(what.value)  # type: ignore[attr-defined]
                return
            apps = self.apps()
            match = match_app(what.value, list(apps))
            if match:
                kind, value = apps[match]
                log.info("opening app %r (%s)", match, kind)
                if kind == "lnk":
                    os.startfile(value)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{value}"],
                                     creationflags=_CREATE_NO_WINDOW)
                return
            builtin = builtin_app(what.value)
            if builtin:
                try:
                    os.startfile(builtin)  # type: ignore[attr-defined]
                    return
                except OSError as e:
                    log.debug("could not start %s: %s", builtin, e)
        except OSError as e:
            raise DesktopError(f"Windows could not open {target!r}: {e}") from None
        self._search_and_open(what.value)

    def _search_and_open(self, name: str) -> None:
        """The last resort: what a person does. Press Win, type the name, press Enter."""
        self.input.tap(VK_WIN)
        time.sleep(0.7)
        self.input.text(name)
        time.sleep(1.0)
        self.input.tap(VK_RETURN)

    # -- settling -----------------------------------------------------------
    def settle(self) -> None:
        """Wait until the foreground window and its title stop changing (at most SETTLE_MAX)."""
        started = time.monotonic()
        last = None
        while True:
            time.sleep(SETTLE_STEP)
            hwnd = self.foreground()
            now = (hwnd, self.window_title(hwnd))
            elapsed = time.monotonic() - started
            if (now == last and elapsed >= SETTLE_MIN) or elapsed >= SETTLE_MAX:
                return
            last = now
