"""Exercise the installer GUI in a temporary project with synthetic data."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sys, time
from unittest.mock import patch
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[2]


sys.path.insert(0, str(ROOT))
import install


def run():
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        project = base / "中文 & 菜单测试"
        project.mkdir()
        first = base / "换掉的目录"
        first.mkdir()
        env = dict(os.environ, APPDATA=tmp, LOCALAPPDATA=tmp, CODEX_HOME=tmp,
                   DSH_HOME=tmp, MEMORY_DSH_SOURCE=tmp)
        root = install.tk.Tk()
        root.withdraw()
        app = install.Installer(root)
        def menu(path, multi=False):
            if app.multi.get() != multi:
                app.mode.invoke()
            for choice in app.selection.values():
                choice.set(multi)
            with patch.dict(os.environ, env), patch.object(install.filedialog, "askdirectory", return_value=str(path)):
                app.rows.winfo_children()[-1 if multi else 0].invoke()
                deadline = time.monotonic() + 180
                while app.busy:
                    root.update()
                    assert time.monotonic() < deadline
                    time.sleep(.02)
            return app.status.cget("text")

        assert "目录不存在" in menu(base/"missing")
        menu("")
        assert not list(project.iterdir()) and not list(first.iterdir())
        # A genuine conflict must leave the original config intact and allow retry.
        conflict = base / "配置冲突"
        (conflict / ".codex").mkdir(parents=True)
        config = conflict / ".codex/config.toml"
        config.write_bytes(b'[mcp_servers.persistent-memory]\ncommand="other"\n')
        before = config.read_bytes()
        assert "为 Codex 安装星途·永续记忆插件失败" in menu(conflict, True) and config.read_bytes() == before
        assert not (conflict / ".trae").exists() and not (conflict / ".dsh").exists()
        assert "星途·永续记忆插件已安装到：Codex。" in menu(project)
        log = menu(project, True)
        assert "星途·永续记忆插件已安装到：Codex、TRAE、DSH" in log, log
        root.destroy()
        assert not list(first.iterdir())
        assert (project/".codex/config.toml").is_file()
        assert (project/".trae/hooks.json").is_file()
        assert (project/".dsh/memory/start.cmd").is_file()
        stores = list(project.glob(".*/memory/data.db"))
        assert len(stores) == 1
        with closing(sqlite3.connect(stores[0])) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        print("PASS: GUI, cancel, conflict, single, update, multi, shared DB")


if __name__ == "__main__":
    run()


