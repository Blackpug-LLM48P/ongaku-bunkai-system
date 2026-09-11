import os
import sys

import numpy as np
import pytest
import soundfile as sf

from ongaku.analysis import analyze, inspect_file
from ongaku.ui import App, parse_time


@pytest.mark.parametrize("text,expected", [("0", 0), ("2:41.2", 161.2), ("1:02:03", 3723), ("1.5", 1.5)])
def test_time_input(text, expected):
    assert parse_time(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", ["1:99", "::", "1:2:3:4", "a", "1:"])
def test_bad_time_input(text):
    with pytest.raises(ValueError):
        parse_time(text)


@pytest.mark.skipif(not os.environ.get("DISPLAY") and sys.platform != "darwin", reason="No desktop display available")
def test_desktop_ui_and_all_tabs(tmp_path):
    import tkinter as tk
    root = tk.Tk()
    app = App(root)
    try:
        sr = 22050
        t = np.arange(sr*3)/sr
        p = tmp_path/"gui-test.wav"
        sf.write(p, .4*np.sin(2*np.pi*440*t), sr)
        app.path = p
        app.info = inspect_file(p)
        app.result = analyze(p)
        app.set_busy(False)
        app.render()
        root.update()
        assert len(app.tabs.tabs()) == 4
        assert str(app.save_button["state"]) == "normal"
        for tab in app.tabs.tabs():
            app.tabs.select(tab)
            root.update()
        assert app.ensure_current() == ""
        app.start.set("1")
        with pytest.raises(ValueError, match="変更"):
            app.ensure_current()
    finally:
        app.close()
