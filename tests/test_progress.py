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


def test_fraction_follows_time_and_never_goes_back(monkeypatch):
    import io

    from reflow import progress

    now = [100.0]
    monkeypatch.setattr(progress.time, "monotonic", lambda: now[0])
    pr = progress.Progress(4, out=io.StringIO())
    pr.begin("読む")
    rest = [30.0]
    pr.remaining = lambda: rest[0]
    now[0] += 10  # 10 秒たって、残り 30 秒 → 25%
    assert pr.fraction() == 0.25
    rest[0] = 90.0  # 残り秒の見積もりが増えても、バーは戻さない
    assert pr.fraction() == 0.25
    rest[0] = 0.0
    assert pr.fraction() == 1.0


def test_fraction_waits_while_remaining_is_unknown():
    import io

    from reflow import progress

    pr = progress.Progress(4, out=io.StringIO())
    pr.remaining = lambda: None  # 時間で進めるが、まだ見積もれない
    pr.finish(pr.begin("読む"))
    assert pr.fraction() == 0.0  # 段階の数（25%）では進めない
