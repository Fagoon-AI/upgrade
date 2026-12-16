import pytest
from upgrade_companion.keys import (
    KEYS,
    MODIFIER_GROUPS,
    VK_ALT,
    VK_CONTROL,
    VK_SHIFT,
    VK_WIN,
    Chord,
    KeyError_,
    parse_chord,
    parse_keys,
    parse_talk_keys,
)


def test_simple_shortcut():
    assert parse_keys("ctrl+s") == [Chord((VK_CONTROL,), (ord("S"),))]


def test_modifier_aliases_and_case():
    assert parse_chord("Control+Shift+S") == Chord((VK_CONTROL, VK_SHIFT), (ord("S"),))
    assert parse_chord("alt+F4") == Chord((VK_ALT,), (0x73,))
    assert parse_chord("option+f4") == parse_chord("alt+f4")
    assert parse_chord("cmd+d") == parse_chord("win+d") == Chord((VK_WIN,), (ord("D"),))


def test_single_keys():
    assert parse_chord("enter") == Chord((), (0x0D,))
    assert parse_chord("return") == parse_chord("enter")
    assert parse_chord("esc") == parse_chord("escape") == Chord((), (0x1B,))
    assert parse_chord("delete").keys == (0x2E,)       # the Delete key, not Backspace
    assert parse_chord("backspace").keys == (0x08,)
    assert parse_chord("page down") == parse_chord("pagedown") == parse_chord("pgdn")
    assert parse_chord("f12").keys == (0x7B,)
    assert parse_chord("7").keys == (ord("7"),)


def test_media_and_volume_keys():
    assert parse_chord("volumeup").keys == (0xAF,)
    assert parse_chord("volume_down").keys == (0xAE,)
    assert parse_chord("mute").keys == (0xAD,)
    assert parse_chord("play pause").keys == (0xB3,)
    assert parse_chord("next track").keys == (0xB0,)


def test_lone_modifier_is_a_tap():
    assert parse_chord("win") == Chord((), (VK_WIN,))
    assert parse_chord("ctrl+shift") == Chord((VK_CONTROL,), (VK_SHIFT,))


def test_plus_key():
    plus = KEYS["plus"]
    assert parse_chord("ctrl++") == parse_chord("ctrl+plus") == Chord((VK_CONTROL,), (plus,))
    assert parse_chord("+") == Chord((), (plus,))


def test_spaces_around_plus_and_sequences():
    assert parse_keys("ctrl + s") == parse_keys("ctrl+s")
    assert parse_keys("alt+f, s") == [parse_chord("alt+f"), parse_chord("s")]
    assert parse_keys("ctrl+k ctrl+s") == [parse_chord("ctrl+k"), parse_chord("ctrl+s")]


def test_press_order_modifiers_down_first_up_last():
    presses = parse_chord("ctrl+shift+s").presses()
    assert presses == [
        (VK_CONTROL, False), (VK_SHIFT, False), (ord("S"), False), (ord("S"), True),
        (VK_SHIFT, True), (VK_CONTROL, True),
    ]


@pytest.mark.parametrize("bad", ["", "   ", "ctrl+banana", "hyper+x", "ctrl+"])
def test_unknown_keys_are_refused(bad):
    if bad == "ctrl+":  # "ctrl+" reads as ctrl and the plus key
        assert parse_chord(bad) == parse_chord("ctrl+plus")
        return
    with pytest.raises(KeyError_):
        parse_keys(bad)


def test_talk_keys():
    groups = parse_talk_keys("ctrl+win")
    assert groups == [MODIFIER_GROUPS[VK_CONTROL], MODIFIER_GROUPS[VK_WIN]]
    assert 0xA3 in groups[0] and 0x5C in groups[1]  # the right-hand keys count too
    assert parse_talk_keys("f9") == [frozenset({0x78})]
