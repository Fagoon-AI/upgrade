import ctypes
import struct

from upgrade_companion.sendinput import (
    INPUT,
    INPUT_KEYBOARD,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    OUR_TAG,
    key_input,
    mouse_input,
    normalize_absolute,
    text_inputs,
)
from upgrade_companion.windows import MAX_ELEMENTS, choose_elements, element_dict


def test_input_structure_has_the_size_windows_expects():
    # 64-bit Windows: 4 (type) + 4 (padding) + 32 (union). 32-bit: 4 + 24.
    assert ctypes.sizeof(INPUT) == (40 if struct.calcsize("P") == 8 else 28)


def test_inputs_carry_our_tag():
    assert key_input(vk=0x41).ki.dwExtraInfo == OUR_TAG
    assert mouse_input(0x0002).mi.dwExtraInfo == OUR_TAG
    assert key_input(vk=0x41).type == INPUT_KEYBOARD


def test_text_inputs_unicode_and_line_breaks():
    events = text_inputs("a\n")
    assert len(events) == 4
    assert events[0].ki.wScan == ord("a") and events[0].ki.dwFlags == KEYEVENTF_UNICODE
    assert events[1].ki.dwFlags == KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
    assert events[2].ki.wVk == 0x0D and events[2].ki.dwFlags == 0         # Enter down
    assert events[3].ki.wVk == 0x0D and events[3].ki.dwFlags == KEYEVENTF_KEYUP
    assert len(text_inputs("a\r\nb")) == 6                                 # CRLF is one Enter
    assert text_inputs("\t")[0].ki.wVk == 0x09


def test_text_inputs_outside_the_basic_plane_use_surrogate_pairs():
    events = text_inputs("😀")
    assert [e.ki.wScan for e in events] == [0xD83D, 0xD83D, 0xDE00, 0xDE00]


def test_normalize_absolute():
    assert normalize_absolute(0, 0, 0, 0, 1920, 1080) == (0, 0)
    assert normalize_absolute(1919, 1079, 0, 0, 1920, 1080) == (65535, 65535)
    assert normalize_absolute(-1920, 0, -1920, 0, 3840, 1080) == (0, 0)   # a monitor to the left
    assert normalize_absolute(5000, 5000, 0, 0, 1920, 1080) == (65535, 65535)


def raw(role, name="", **more):
    return {"role": role, "name": name, "value": "", "enabled": True, "focused": False, "password": False,
            "width": 10, "height": 10, **more}


def test_choose_elements_keeps_named_controls_and_unnamed_edits():
    items = [raw("button", "Save"), raw("button", ""), raw("edit", ""), raw("text", "Hello"),
             raw("button", "Hidden", width=0), raw(None, "pane")]
    chosen = choose_elements(items)
    assert [(c["role"], c["name"]) for c in chosen] == [("button", "Save"), ("edit", ""), ("text", "Hello")]


def test_choose_elements_drops_labels_in_big_windows_and_caps_the_list():
    items = [raw("text", "label")] + [raw("button", f"b{i}") for i in range(200)]
    items += [raw("edit", "Search", focused=True)]
    chosen = choose_elements(items)
    assert len(chosen) == MAX_ELEMENTS
    assert all(c["role"] != "text" for c in chosen)
    assert chosen[-1]["name"] == "Search"            # the focused edit survives the cap
    assert chosen[0]["name"] == "b0"                 # screen order is kept


def test_element_dict_hides_password_values_and_trims():
    e = element_dict(3, "edit", "Password", "hunter2", True, True, True)
    assert e == {"id": 3, "role": "edit", "name": "Password", "value": "", "enabled": True, "focused": True,
                 "password": True}
    assert len(element_dict(1, "edit", "n" * 500, "v" * 500, True, False, False)["value"]) == 200
