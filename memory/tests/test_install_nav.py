from pathlib import Path
from unittest.mock import patch
import importlib.util
import pytest

spec = importlib.util.spec_from_file_location("installer", Path(__file__).resolve().parents[2] / "install.py")
menu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(menu)


@pytest.fixture
def app():
    root = menu.tk.Tk()
    root.withdraw()
    try:
        with patch.object(menu, "check_packages"):
            yield menu.Installer(root)
    finally:
        root.destroy()


def test_cancel(app):
    with patch.object(menu.filedialog, "askdirectory", return_value="") as dialog, patch.object(menu, "Thread") as worker:
        app.rows.winfo_children()[1].invoke()
        assert "AGENTS.md" in dialog.call_args.kwargs["title"]
        assert all(call.kwargs["target"] != app.run for call in worker.call_args_list)
        assert not app.busy


def test_single(app, tmp_path):
    with patch.object(menu.filedialog, "askdirectory", return_value=str(tmp_path)), patch.object(menu, "Thread") as worker:
        app.rows.winfo_children()[0].invoke()
        assert worker.call_args.kwargs["args"] == (tmp_path, ["Codex"])
        assert worker.call_args.kwargs["target"] == app.run
        assert app.progress.winfo_manager() == "pack"
        assert app.cancel.pack_info()["side"] == "right"
        assert app.status.master == app.cancel.master
        app.close()
        assert app.stop.is_set()


def test_multi(app, tmp_path):
    app.mode.invoke()
    buttons = app.rows.winfo_children()
    with patch.object(menu.filedialog, "askdirectory", return_value=str(tmp_path)) as dialog, patch.object(menu, "Thread") as worker:
        buttons[-1].invoke()
        dialog.assert_not_called()
        buttons[0].invoke()
        buttons[2].invoke()
        buttons[-1].invoke()
        assert worker.call_args.kwargs["args"] == (tmp_path, ["Codex", "DSH"])
        app.events.put((True, "完成"))
        app.poll()
        assert not app.progress.winfo_manager()
        assert not app.busy and app.status.cget("text") == "完成"
