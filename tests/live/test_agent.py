"""The agent loop on the simulated desktop, with scripted models."""

import asyncio

import pytest

from src.services.live import prompt
from src.services.live.agent import Agent, Settings
from src.services.live.instant import instant

from .sim import Calculator, Notepad, SimDesktop
from .tasks import TASKS


class Recorder:
    def __init__(self, answer: bool = True) -> None:
        self.events, self.said, self.asked, self.answer = [], [], [], answer

    async def emit(self, event):
        self.events.append(event)

    async def confirm(self, command, reason):
        self.asked.append((command, reason))
        return self.answer

    async def say(self, text):
        self.said.append(text)

    def steps(self, state):
        return [e["command"] for e in self.events if e["type"] == "step" and e["state"] == state]


class Script:
    """A model that replies with prepared lines, one per turn."""

    provider, name = "test", "script"

    def __init__(self, *replies: str, small: bool = True) -> None:
        self.replies, self.small, self.prompts, self.grammars = list(replies), small, [], []

    async def complete(self, messages, *, grammar=None, max_tokens=160):
        self.system = messages[0]["content"]
        self.prompts.append(messages[-1]["content"])
        self.grammars.append(grammar)
        return self.replies.pop(0) if self.replies else "done"


def desk_with(app=None, **kw):
    desk = SimDesktop()
    if app:
        desk.start(app, **kw)
    return desk


@pytest.mark.parametrize("task", [t for t in TASKS if t.instant], ids=lambda t: t.request)
async def test_requests_that_need_no_model(task):
    desk, events, brain = SimDesktop(), Recorder(), Script()
    task.setup(desk)
    outcome = await Agent(brain, desk, events).run(task.request)
    assert outcome.ok and outcome.model_calls == 0 and not brain.prompts
    assert task.check(desk, events.said)
    assert events.events[-1] == {"type": "done", "ok": True, "summary": outcome.summary}


async def test_model_steps_see_the_screen_and_earlier_steps():
    desk, events = desk_with("notepad", text="hi"), Recorder()
    brain = Script("key ctrl+s", 'type "File name" "notes"', 'press "Save"', "done")
    outcome = await Agent(brain, desk, events).run("save this file as notes")
    assert outcome.ok and desk.files == {"notes": "hi"}
    assert outcome.steps == ["key ctrl+s", 'type "File name" "notes"', 'press "Save"']
    assert 'edit "File name"' in brain.prompts[1] and "1. key ctrl+s" in brain.prompts[1]
    assert all(g and "press" in g for g in brain.grammars)  # a small model is held to the screen's controls


async def test_a_question_is_answered_in_words_and_ends_the_request():
    desk, events, brain = desk_with("notepad"), Recorder(), Script('say "Paris."')
    outcome = await Agent(brain, desk, events).run("what is the capital of France?")
    assert outcome.ok and events.said == ["Paris."] and desk.log == []
    assert brain.grammars[0].startswith("root ::= say")


async def test_without_a_computer_it_answers_but_cannot_act():
    events = Recorder()
    assert (await Agent(Script('say "Hello!"'), None, events).run("say hello to me")).ok
    events = Recorder()
    outcome = await Agent(Script(), None, events).run("open notepad")
    assert not outcome.ok and "desktop app" in events.said[0]


async def test_risky_step_asks_first_and_stops_on_no():
    desk, events = desk_with("mail", composing=True), Recorder(answer=False)
    outcome = await Agent(Script('press "Send"'), desk, events).run("send it")
    assert not outcome.ok and desk.sent == [] and events.asked == [('press "Send"', 'presses "Send"')]
    assert events.steps("declined") == ['press "Send"']

    desk, events = desk_with("mail", composing=True), Recorder(answer=True)
    assert (await Agent(Script('press "Send"', "done"), desk, events).run("send it")).ok and len(desk.sent) == 1


async def test_confirmations_off_runs_risky_steps():
    desk, events = desk_with("mail", composing=True), Recorder(answer=False)
    await Agent(Script('press "Send"', "done"), desk, events, settings=Settings(confirmations=False)).run("send it")
    assert len(desk.sent) == 1 and events.asked == []


async def test_dangerous_text_is_refused():
    desk, events = desk_with("notepad"), Recorder()
    outcome = await Agent(Script('type "del /s /q C:\\\\Users"'), desk, events).run("clean up my disk")
    assert not outcome.ok and desk.log == [] and events.steps("denied") and "won't" in events.said[0]


async def test_closing_is_asked_about_unless_that_was_the_request():
    desk, events = desk_with("notepad"), Recorder(answer=False)
    await Agent(Script("key alt+f4"), desk, events).run("tidy up")
    assert desk.window(Notepad) is not None and events.asked

    desk, events = desk_with("notepad"), Recorder(answer=False)
    assert (await Agent(Script(), desk, events).run("close this window")).ok
    assert desk.window(Notepad) is None and not events.asked


async def test_a_control_that_is_not_there_is_reported_to_the_model_then_given_up():
    desk, events = desk_with("notepad"), Recorder()
    brain = Script('press "Nope"', 'press "Still nope"')
    outcome = await Agent(brain, desk, events).run("do the thing")
    assert not outcome.ok and "failed: there is no control named" in brain.prompts[1] and len(brain.prompts) == 2


async def test_small_model_repeating_itself_is_finished_not_run_again():
    desk, events = SimDesktop(), Recorder()
    desk.start("settings").page = "Personalization"
    outcome = await Agent(Script('press "Dark mode"', 'press "Dark mode"'), desk, events).run("turn on dark mode")
    assert outcome.ok and desk.toggles["Dark mode"] is True  # pressed once, not toggled back


async def test_small_model_slips_are_repaired():
    desk, events = desk_with("calculator"), Recorder()
    await Agent(Script('open "Seven"', 'type "Plus"', "done"), desk, events).run("seven plus")
    assert [c.get("name") for c in desk.log] == ["Seven", "Plus"]


async def test_waiting_part_falls_back_to_the_model_when_not_understood():
    desk, events = SimDesktop(), Recorder()
    brain = Script('press "Nine"', "done")
    outcome = await Agent(brain, desk, events).run("open the calculator and press the biggest digit")
    assert outcome.ok and desk.window(Calculator).display == "9" and '1. open "calculator"' in brain.prompts[0]


async def test_capable_model_may_plan_several_steps_and_use_tools(monkeypatch):
    from src.services.live import tools

    async def lookup(args, ctx):
        return f"the answer for {args['q']} is 42"

    monkeypatch.setitem(tools.REGISTRY, "lookup", tools.Tool("lookup", "Looks things up.", {"q": "question"}, lookup))
    desk, events = desk_with("notepad"), Recorder()
    brain = Script('tool lookup {"q": "life"}', 'type "Text editor" "42"\ndone', small=False)
    outcome = await Agent(brain, desk, events).run("write the answer to life in notepad")
    assert outcome.ok and desk.window(Notepad).text == "42"
    assert "the answer for life is 42" in brain.prompts[1] and 'tool lookup {"q": "<question>"}' in brain.system
    assert brain.grammars == [None, None]  # no grammar for a provider model


async def test_too_many_turns_gives_up():
    desk, events = desk_with("browser"), Recorder()
    brain = Script(*["scroll down", "scroll up"] * 10)
    outcome = await Agent(brain, desk, events).run("find the thing")
    assert not outcome.ok and "too many steps" in events.said[-1]


async def test_stop_cancels_and_reports():
    class Slow(Script):
        async def complete(self, messages, **kw):
            await asyncio.sleep(30)

    desk, events = desk_with("notepad"), Recorder()
    task = asyncio.create_task(Agent(Slow(), desk, events).run("write a poem"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert events.events[-1] == {"type": "done", "ok": False, "summary": "Stopped."}


def test_every_instant_task_really_needs_no_model():
    for task in TASKS:
        if task.instant:
            assert instant(task.request, None) is not None or task.request.lower().startswith(("press", "open the", "search"))


# --- a model that lost the thread ---
NOISE = 'say "()reon.LAlaughterILAalars.' + "LAlaughter" * 30 + "ILA" * 60 + '"'


def test_noise_is_told_from_language():
    assert prompt.looks_broken(NOISE)
    assert prompt.looks_broken('say "' + "ha " * 80 + '"')
    long_answer = ('say "The Seine runs through Paris for about thirteen kilometres, past the Louvre and Notre-Dame, '
                   'before it turns north-west towards Rouen and reaches the sea at Le Havre, some 780 km from its source."')
    assert not prompt.looks_broken(long_answer)
    assert not prompt.looks_broken('say "巴黎是法国的首都，位于塞纳河畔，是欧洲最大的城市之一，以卢浮宫、埃菲尔铁塔和巴黎圣母院闻名于世，每年吸引数千万游客前来参观。"')
    assert not prompt.looks_broken('press "Save"') and not prompt.looks_broken("")
    # Fragments that do not repeat much, run together (seen from the 1.5B model).
    assert prompt.looks_broken('say "../../../../laughterGroinkerALARalars高昂GrolaughterMerdeCreatorsannunciLowerCaseadesh@dynamicprayluetAlamclaimakens"')
    assert not prompt.looks_broken('open "https://www.google.com/search?q=' + "long+query+" * 12 + '"')


async def test_noise_from_the_model_is_neither_spoken_nor_done():
    events = Recorder()
    out = await Agent(Script(NOISE), None, events).run("what is the capital of Italy?")
    assert out.ok is False and not [e for e in events.said if "laughter" in e]


async def test_local_model_is_asked_again_on_a_clean_context_after_noise(monkeypatch):
    from src.llms import local_engine
    from src.services.live.brain import LocalBrain

    replies, resets = [NOISE, 'say "Rome."'], []

    async def chat(name, messages, **options):
        return replies.pop(0)

    async def forget(name):
        resets.append(name)

    monkeypatch.setattr(local_engine, "chat", chat)
    monkeypatch.setattr(local_engine, "forget", forget)
    assert await LocalBrain("qwen2.5:1.5b").complete([{"role": "user", "content": "hi"}]) == 'say "Rome."'
    assert resets == ["qwen2.5:1.5b"]


async def test_local_models_run_on_a_thread_of_their_own(monkeypatch):
    """Not on a shared worker thread: other native code that ran there (speech
    recognition) leaves the processor's AMX state changed, and llama.cpp then
    computes noise (see src/llms/local_engine.py)."""
    import threading

    from src.llms import local_engine

    where = []

    def complete(model, messages, options):
        where.append(threading.current_thread().name)
        return "ok", {}

    class Model:
        def embed(self, text):
            where.append(threading.current_thread().name)
            return [0.0, 1.0]

    monkeypatch.setattr(local_engine, "_complete", complete)
    monkeypatch.setattr(local_engine, "_get", lambda model: (Model(), threading.Lock()))
    await asyncio.to_thread(lambda: None)  # the shared pool exists and has a free thread
    assert await local_engine.chat("m", []) == "ok"
    assert (await local_engine.chat_with_usage("m", []))[0] == "ok"
    assert await local_engine.embed("m", "text") == [0.0, 1.0]
    assert len(where) == 3 and len(set(where)) == 1 and where[0].startswith("local-llm")
