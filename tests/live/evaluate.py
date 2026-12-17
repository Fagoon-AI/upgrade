"""Score the Live agent on the simulated desktop with a real model.

    LOCAL_MODELS_DIR=/path/to/models python -m tests.live.evaluate qwen2.5:1.5b
    python -m tests.live.evaluate openai:gpt-4o-mini --user <user id>

Prints each request, what the agent did, whether the end state is right and
how long it took. Confirmations are answered "yes".
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from src.services.live import profile
from src.services.live.agent import Agent
from src.services.live.brain import brain_for
from src.services.live.instant import instant

from .sim import SimDesktop
from .tasks import TASKS, Task

# What every request starts with for a user who kept the defaults.
INTRO = profile.introduction(dict(profile.DEFAULT))


class Recorder:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.confirmed: list[str] = []

    async def emit(self, event: dict) -> None:
        pass

    async def confirm(self, command: str, reason: str) -> bool:
        self.confirmed.append(command)
        return True

    async def say(self, text: str) -> None:
        self.said.append(text)


async def run_task(task: Task, brain) -> tuple[bool, SimDesktop, Recorder, object]:
    desk, events = SimDesktop(), Recorder()
    task.setup(desk)
    outcome = await Agent(brain, desk, events, intro=INTRO).run(task.request)
    try:
        ok = bool(task.check(desk, events.said))
    except AttributeError:  # the window the check looks at is gone
        ok = False
    return ok, desk, events, outcome


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", help="provider:name, or a local model name")
    parser.add_argument("--user", default=None, help="user id whose API keys to use (cloud providers)")
    parser.add_argument("--only", default="", help="run only requests containing this text")
    args = parser.parse_args()
    provider, _, name = args.model.partition(":") if args.model.split(":")[0] in (
        "openai", "anthropic", "gemini", "groq", "ollama") else ("ollama", ":", args.model)
    brain = await brain_for({"provider": provider, "name": name}, args.user)
    print(f"model: {brain.provider}:{brain.name} ({'local, grammar-held' if brain.small else 'provider'})\n")

    groups: dict[str, list[bool]] = {}
    times: list[float] = []
    for task in TASKS:
        if args.only and args.only.lower() not in task.request.lower():
            continue
        started = time.perf_counter()
        ok, _desk, events, outcome = await run_task(task, brain)
        took = time.perf_counter() - started
        group = "no model" if task.instant else task.kind
        groups.setdefault(group, []).append(ok)
        if task.instant and instant(task.request, None) is None and outcome.model_calls:
            group += " (!model used)"
        if not task.instant:
            times.append(took / max(outcome.model_calls, 1))
        steps = " | ".join(outcome.steps) or "-"
        said = f"  said: {events.said[-1]!r}" if events.said else ""
        print(f"{'OK  ' if ok else 'FAIL'} [{group:8}] {task.request!r}  {took:.1f}s  calls={outcome.model_calls}\n       {steps}{said}")
    print()
    total = sum(len(v) for v in groups.values())
    right = sum(sum(v) for v in groups.values())
    for group, results in groups.items():
        print(f"{group:9} {sum(results)}/{len(results)}")
    print(f"{'all':9} {right}/{total}")
    if times:
        print(f"seconds per model step: {sum(times) / len(times):.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
