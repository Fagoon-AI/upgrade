"""One request, start to finish: understand it, look at the window, act,
look again, until it is done.

The loop does not know about WebSockets, speech or Windows. It talks to a
Computer (reads the screen, runs commands) and to Events (tells the user what
is happening, asks them to confirm). That keeps it testable against a
simulated desktop (tests/live/sim.py).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from loguru import logger

from . import prompt, safety, tools
from .brain import Brain
from .commands import Command, format_command, parse_reply
from .instant import instant, resolve
from .screen import Screen

MAX_TURNS_SMALL, MAX_TURNS = 8, 20
MAX_STEPS = 30
SCREEN_LIMIT_SMALL, SCREEN_LIMIT = 60, 150


class Computer(Protocol):
    name: str

    async def observe(self) -> Screen: ...
    async def execute(self, command: dict[str, Any]) -> tuple[bool, str, Screen | None]: ...


class Events(Protocol):
    async def emit(self, event: dict[str, Any]) -> None: ...
    async def confirm(self, command: str, reason: str) -> bool: ...
    async def say(self, text: str) -> None: ...


@dataclass
class Outcome:
    ok: bool
    summary: str = ""
    steps: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    model_calls: int = 0
    seconds: float = 0.0


@dataclass
class Settings:
    confirmations: bool = True


class Agent:
    def __init__(self, brain: Brain, computer: Computer | None, events: Events, *,
                 settings: Settings | None = None, context: tools.ToolContext | None = None,
                 earlier: list[str] | None = None, answers: list[tuple[str, str]] | None = None,
                 intro: str = "") -> None:
        self.brain, self.computer, self.events = brain, computer, events
        self.settings = settings or Settings()
        self.context = context or tools.ToolContext()
        self.earlier = earlier or []   # "request -> what came of it", for a model that can use it
        self.answers = answers or []   # (question, answer) just given: what "and tomorrow?" refers to
        self.intro = intro             # who the assistant is (profile.introduction)

    async def run(self, request: str) -> Outcome:
        started = time.perf_counter()
        out = Outcome(ok=False)
        try:
            await self._run(request.strip(), out)
        except asyncio.CancelledError:
            out.ok, out.summary = False, "Stopped."
            await self._finish(out, started)
            raise
        except Exception as e:  # noqa: BLE001 - the user hears about it; the session lives on
            logger.exception(f"Live: request failed: {e}")
            out.ok, out.summary = False, "Something went wrong on my side."
            await self.events.say(out.summary)
        await self._finish(out, started)
        return out

    async def _finish(self, out: Outcome, started: float) -> None:
        out.seconds = time.perf_counter() - started
        await self.events.emit({"type": "status", "state": "idle"})
        await self.events.emit({"type": "done", "ok": out.ok, "summary": out.summary})

    async def _fail(self, out: Outcome, why: str) -> None:
        out.ok, out.summary = False, why
        await self.events.say(why)

    async def _run(self, request: str, out: Outcome) -> None:
        events, brain = self.events, self.brain
        screen: Screen | None = None
        if self.computer is not None:
            await events.emit({"type": "status", "state": "acting"})
            screen = await self.computer.observe()

        queue: list[Command | str] = instant(request, screen) or []
        planned_by_model = not queue
        asked_to_close = len(queue) == 2 and isinstance(queue[0], Command) and queue[0].kind == "key"
        turns, failures, last, repeats, n = 0, 0, None, 0, 0
        max_turns = MAX_TURNS_SMALL if brain.small else MAX_TURNS

        while True:
            if not queue:
                if not planned_by_model:  # an instant plan that ran out without `done`
                    out.ok, out.summary = True, "Done."
                    return
                if turns >= max_turns or n >= MAX_STEPS:
                    return await self._fail(out, "I couldn't finish that: it is taking too many steps.")
                await events.emit({"type": "status", "state": "thinking"})
                queue = await self._plan(request, screen, out.steps)
                turns += 1
                out.model_calls += 1
                if not queue:
                    return await self._fail(out, "I didn't understand what to do.")
            command = queue.pop(0)
            if isinstance(command, str):  # a part of an instant plan that waited for this screen
                resolved = resolve(command, screen)
                if resolved:
                    queue[:0] = resolved
                else:  # not understood after all: the model takes the request from here
                    queue, planned_by_model = [], True
                continue
            text = format_command(command)

            if command.kind == "done":
                out.ok, out.summary = True, out.said[-1] if out.said else "Done."
                return
            if command.kind == "say":
                out.said.append(command.text)
                await events.say(command.text)
                if brain.small or not queue:
                    # An answer ends the request. (A small model that says
                    # something has nothing further planned.)
                    out.ok, out.summary = True, command.text
                    return
                continue
            if command.kind == "wait":
                await asyncio.sleep(float(command.text))
                continue

            # A model that gives the step it just gave has nothing new to do.
            # For a small model that means it is finished (and pressing a
            # switch twice would undo it); a capable one may repeat a few times.
            if planned_by_model and command == last:
                repeats += 1
                if brain.small or command.kind in ("type", "open"):
                    out.ok, out.summary = True, "Done."
                    return
                if repeats >= 3:
                    return await self._fail(out, "I got stuck repeating the same step.")
            else:
                repeats = 0

            n += 1
            if command.kind == "tool":
                label = tools.doing(command.target)  # shown in place of the command text
                await events.emit({"type": "step", "n": n, "command": text, "label": label, "state": "running",
                                   "detail": ""})
                result = await tools.run(command.target, command.text, self.context)
                failed = result.startswith("error:")
                out.steps.append(f"{text} -> {result}")
                await events.emit({"type": "step", "n": n, "command": text, "label": label,
                                   "state": "failed" if failed else "done", "detail": result[:200]})
                last = command
                if not planned_by_model:  # asked for by name ("build me a workflow..."): the result is the answer
                    if failed:
                        return await self._fail(out, f"I couldn't do that: {result[6:].strip().rstrip('.')}.")
                    out.said.append(result)
                    await events.say(result)
                    out.ok, out.summary = True, result
                    return
                continue

            if self.computer is None:
                return await self._fail(out, "I can answer questions here, but to control apps I need the Upgrade desktop app running on your Windows computer.")

            wire, problem = self._wire(command, screen)
            if problem:
                failures += 1
                out.steps.append(f"{text} (failed: {problem})")
                await events.emit({"type": "step", "n": n, "command": text, "state": "failed", "detail": problem})
                queue.clear()
                if failures >= 2:
                    return await self._fail(out, f"I couldn't do that: {problem}.")
                planned_by_model, last = True, command
                continue

            verdict = safety.check(command, screen, confirmations=self.settings.confirmations,
                                   asked_to_close=asked_to_close)
            if verdict.action == safety.DENY:
                await events.emit({"type": "step", "n": n, "command": text, "state": "denied", "detail": verdict.reason})
                return await self._fail(out, f"I won't do that: {verdict.reason}.")
            if verdict.action == safety.CONFIRM:
                await events.emit({"type": "status", "state": "waiting"})
                if not await events.confirm(text, verdict.reason):
                    await events.emit({"type": "step", "n": n, "command": text, "state": "declined", "detail": verdict.reason})
                    out.ok, out.summary = False, "Okay, I left it."
                    await events.say(out.summary)
                    return

            await events.emit({"type": "status", "state": "acting"})
            await events.emit({"type": "step", "n": n, "command": text, "state": "running", "detail": ""})
            ok, error, new_screen = await self.computer.execute(wire)
            if ok:
                failures = 0
                out.steps.append(text)
                await events.emit({"type": "step", "n": n, "command": text, "state": "done", "detail": ""})
            else:
                if getattr(self.computer, "lost", False):
                    await events.emit({"type": "step", "n": n, "command": text, "state": "failed", "detail": error})
                    return await self._fail(out, "I lost the connection to your computer.")
                failures += 1
                error = error or "it did not work"
                out.steps.append(f"{text} (failed: {error})")
                await events.emit({"type": "step", "n": n, "command": text, "state": "failed", "detail": error})
                queue.clear()
                if failures >= 2:
                    return await self._fail(out, f"I couldn't do that: {error}.")
                planned_by_model = True
            screen = new_screen if new_screen is not None else await self.computer.observe()
            last = command

    def _wire(self, command: Command, screen: Screen | None) -> tuple[dict[str, Any], str]:
        """The command as the computer runs it, or why it cannot be run."""
        kind = command.kind
        if kind == "press":
            element = screen.find(command.target) if screen else None
            if element is None:
                return {}, f'there is no control named "{command.target}" in this window'
            return {"kind": "press", "element": element.id, "name": element.label}, ""
        if kind == "type":
            if not command.target:
                return {"kind": "type", "element": None, "name": "", "text": command.text}, ""
            element = (screen.find(command.target, editable=True) or screen.find(command.target)) if screen else None
            if element is None:
                return {}, f'there is no text box named "{command.target}" in this window'
            return {"kind": "type", "element": element.id, "name": element.label, "text": command.text}, ""
        if kind == "key":
            return {"kind": "key", "keys": command.text}, ""
        if kind == "open":
            return {"kind": "open", "target": command.target}, ""
        if kind == "scroll":
            return {"kind": "scroll", "direction": command.text, "amount": 3}, ""
        return {}, f"I don't know how to {kind}"

    async def _plan(self, request: str, screen: Screen | None, steps: list[str]) -> list[Command]:
        brain = self.brain
        if brain.small:
            question = screen is None or (not steps and prompt.is_question(request))
            reply = await brain.complete(
                prompt.messages(request, screen, steps, limit=SCREEN_LIMIT_SMALL, intro=self.intro,
                                answers=self.answers if question else None),
                grammar=prompt.grammar(screen, limit=SCREEN_LIMIT_SMALL, only_say=question),
                max_tokens=220 if question else 110,
            )
            commands = parse_reply(reply, limit=1)
        else:
            shown = request if not self.earlier else request + "\n(Earlier: " + "; ".join(self.earlier) + ")"
            reply = await brain.complete(
                prompt.messages(shown, screen, steps, limit=SCREEN_LIMIT, tools=tools.describe(self.context), multi=True,
                                intro=self.intro, answers=self.answers),
                max_tokens=300,
            )
            commands = parse_reply(reply, limit=3)
        logger.debug(f"Live: {brain.name} -> {reply.strip()[:300]!r}")
        if prompt.looks_broken(reply):
            logger.warning(f"Live: {brain.name} answered with noise; nothing is done with it")
            return []
        return [self._repair(c, screen) for c in commands]

    @staticmethod
    def _repair(command: Command, screen: Screen | None) -> Command:
        """Fix the two slips small models make: `open "X"` and `type "X"` for a
        control X that is right there to be pressed."""
        if screen is None:
            return command
        if command.kind == "open":
            hit = screen.find(command.target)
            if hit is not None and hit.name.casefold() == command.target.casefold() and not hit.editable:
                return Command("press", target=hit.label)
        if command.kind == "type" and not command.target:
            hit = next((e for e in screen.elements if not e.editable and e.name.casefold() == command.text.casefold()), None)
            if hit is not None and not (screen.focused and screen.focused.editable):
                return Command("press", target=hit.label)
        return command
