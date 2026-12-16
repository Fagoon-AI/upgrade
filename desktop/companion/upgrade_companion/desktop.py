"""What the companion needs from a computer, and a stand-in for tests.

The real implementation is windows.WindowsDesktop. All methods are called
from one worker thread, one at a time.
"""

from __future__ import annotations

from typing import Any, Protocol


class DesktopError(Exception):
    """A command could not be carried out; the message is shown to the user."""


class Desktop(Protocol):
    def observe(self) -> dict[str, Any]:
        """The active window: {"window", "app", "elements": [{"id", "role", "name",
        "value", "enabled", "focused", "password"}]}. Element ids stay valid until
        the next observe()."""

    def press(self, element: int) -> None: ...

    def type_text(self, element: int | None, text: str) -> None:
        """Put text into the element, or type at the cursor when element is None."""

    def key(self, keys: str) -> None: ...

    def open(self, target: str) -> None:
        """Open an app, file, folder or web address by name."""

    def scroll(self, direction: str, amount: int) -> None: ...

    def settle(self) -> None:
        """Wait (briefly) until the window stops changing after a command."""

    def find(self, name: str) -> int | None:
        """The id of the element with this name on the last screen, if any."""


class FakeDesktop:
    """A pretend computer: one window with a few controls. Records every call.

    Typing into an edit sets its value; pressing sets `pressed`; opening
    something changes the window title. Enough to exercise the client loop.
    """

    def __init__(self, window: str = "Untitled - Notepad", app: str = "notepad.exe",
                 elements: list[dict[str, Any]] | None = None) -> None:
        self.window, self.app = window, app
        self.elements: list[dict[str, Any]] = elements if elements is not None else [
            {"id": 1, "role": "menu item", "name": "File"},
            {"id": 2, "role": "document", "name": "Text editor", "focused": True},
            {"id": 3, "role": "button", "name": "Close"},
            {"id": 4, "role": "edit", "name": "Secret", "password": True, "value": "hunter2"},
        ]
        self.calls: list[tuple] = []
        self.fail_next: str | None = None

    def _element(self, element: int) -> dict[str, Any]:
        for e in self.elements:
            if e["id"] == element:
                return e
        raise DesktopError("That control is no longer on the screen.")

    def _record(self, *call: Any) -> None:
        self.calls.append(call)
        if self.fail_next:
            message, self.fail_next = self.fail_next, None
            raise DesktopError(message)

    def observe(self) -> dict[str, Any]:
        return {
            "window": self.window,
            "app": self.app,
            "elements": [
                {
                    "id": e["id"], "role": e["role"], "name": e.get("name", ""),
                    "value": "" if e.get("password") else e.get("value", ""),
                    "enabled": e.get("enabled", True), "focused": e.get("focused", False),
                    "password": e.get("password", False),
                }
                for e in self.elements
            ],
        }

    def press(self, element: int) -> None:
        self._record("press", element)
        self._element(element)["pressed"] = True

    def type_text(self, element: int | None, text: str) -> None:
        self._record("type", element, text)
        if element is None:
            target = next((e for e in self.elements if e.get("focused")), None)
            if target is None:
                return
            target["value"] = target.get("value", "") + text
        else:
            self._element(element)["value"] = text

    def key(self, keys: str) -> None:
        from .keys import parse_keys

        parse_keys(keys)  # the same validation as the real desktop
        self._record("key", keys)

    def open(self, target: str) -> None:
        self._record("open", target)
        self.window, self.app = target, target.lower() + ".exe"

    def scroll(self, direction: str, amount: int) -> None:
        self._record("scroll", direction, amount)

    def settle(self) -> None:
        pass

    def find(self, name: str) -> int | None:
        wanted = name.strip().casefold()
        return next((e["id"] for e in self.elements if e.get("name", "").casefold() == wanted), None)
