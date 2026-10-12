from reflow.progress import DOTS, PAUSE, bar_cycle, eta_cycle, render_bar, text_cycle


def test_text_cycle_types_chars_then_dots_then_pauses():
    frames = list(text_cycle("> ", "The sum", width=2 + 4 + len(DOTS)))
    assert frames[:5] == ["> ", "> T", "> Th", "> The", "> The "]
    assert frames[5:9] == ["> The .", "> The ..", "> The ...", "> The ...."]
    assert frames[9:] == ["> The ...."] * PAUSE


def test_text_cycle_short_text_ends_at_last_char():
    frames = list(text_cycle("", "ab", width=80))
    assert frames[:4] == ["", "a", "ab", "ab."]


def test_bar_cycle_fills_then_pauses():
    frames = list(bar_cycle(3))
    assert frames[:4] == [0, 1, 2, 3]
    assert frames[4:] == [3] * PAUSE


def test_render_bar_filled_override_keeps_percentage():
    bar = render_bar(0.5, 30, filled=3)[1]
    assert bar.startswith("###") and not bar.startswith("####") and bar.endswith(" 50%")


def test_eta_cycle_types_chars_then_pauses():
    frames = list(eta_cycle("372秒"))
    assert frames[:5] == ["", "3", "37", "372", "372秒"]
    assert frames[5:] == ["372秒"] * PAUSE
