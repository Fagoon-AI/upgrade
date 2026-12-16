from upgrade_companion.hotkey import STOP, TALK_END, TALK_START, TalkKeys

CTRL, RCTRL, WIN, ESC, A = 0xA2, 0xA3, 0x5B, 0x1B, 0x41


def test_hold_both_keys_to_talk_release_either_to_send():
    keys = TalkKeys("ctrl+win")
    assert keys.on_key(CTRL, True, now=0) is None
    assert keys.on_key(WIN, True, now=0.1) == TALK_START
    assert keys.on_key(WIN, True, now=0.2) is None          # auto-repeat
    assert keys.on_key(A, True, now=0.3) is None            # other keys don't end it
    assert keys.on_key(A, False, now=0.4) is None
    assert keys.on_key(CTRL, False, now=1.0) == TALK_END
    assert keys.on_key(WIN, False, now=1.1) is None


def test_right_hand_modifier_counts():
    keys = TalkKeys("ctrl+win")
    keys.on_key(RCTRL, True, now=0)
    assert keys.on_key(WIN, True, now=0) == TALK_START


def test_one_key_alone_does_nothing():
    keys = TalkKeys("ctrl+win")
    assert keys.on_key(CTRL, True, now=0) is None
    assert keys.on_key(CTRL, False, now=0.5) is None


def test_single_talk_key():
    keys = TalkKeys("f9")
    assert keys.on_key(0x78, True, now=0) == TALK_START
    assert keys.on_key(0x78, False, now=1) == TALK_END


def test_escape_twice_quickly_stops():
    keys = TalkKeys()
    assert keys.on_key(ESC, True, now=10.0) is None
    keys.on_key(ESC, False, now=10.05)
    assert keys.on_key(ESC, True, now=10.4) == STOP
    keys.on_key(ESC, False, now=10.45)
    assert keys.on_key(ESC, True, now=10.5) is None         # a third press starts over


def test_escape_twice_slowly_or_held_does_not_stop():
    keys = TalkKeys()
    keys.on_key(ESC, True, now=0)
    keys.on_key(ESC, False, now=0.1)
    assert keys.on_key(ESC, True, now=2.0) is None
    held = TalkKeys()
    held.on_key(ESC, True, now=0)
    assert held.on_key(ESC, True, now=0.1) is None          # auto-repeat of one long press


def test_injected_keys_are_ignored():
    keys = TalkKeys("ctrl+win")
    assert keys.on_key(CTRL, True, injected=True, now=0) is None
    assert keys.on_key(WIN, True, injected=True, now=0) is None
    assert not keys.talking
    assert keys.on_key(ESC, True, injected=True, now=1) is None
    assert keys.on_key(ESC, True, injected=True, now=1.1) is None


def test_sync_forgets_keys_whose_release_was_missed():
    keys = TalkKeys("ctrl+win")
    keys.on_key(WIN, True, now=0)                           # Win+L: the key-up never arrives
    assert keys.sync(lambda vk: False) is None
    assert keys.on_key(CTRL, True, now=60) is None          # Ctrl alone must not start a talk
    keys.on_key(WIN, True, now=61)
    assert keys.talking
    assert keys.sync(lambda vk: vk == CTRL) == TALK_END


def test_reset_ends_a_talk():
    keys = TalkKeys("f9")
    keys.on_key(0x78, True, now=0)
    assert keys.reset() == TALK_END
    assert keys.reset() is None
