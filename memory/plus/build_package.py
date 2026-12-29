"""Build an offline Windows Python 3.12 installer without any user data."""
from pathlib import Path
import sys
from importlib.metadata import distribution
from packaging.requirements import Requirement
from zipfile import ZipFile, ZIP_DEFLATED

plus = Path(__file__).resolve().parent
# Windows accepts case aliases. Verify the spelling saved on disk before writing.
if plus.name != "plus":
    raise SystemExit("打包目录必须为 memory/plus，请检查磁盘目录大小写")
site = Path(sys.prefix)/"Lib/site-packages"
out = plus
# Portable builds opt in to reusable modules only. Host UI and data stay local.
PORTABLE_CORE = "association history_store turn_store turn_index organize inverted ranking dialogue briefing semantic_local gallery originals todos editor worklog brief_scope project_panel project_store trae_stream".split()
PORTABLE_FILES = {"dsh/read.cjs", "sync_worker.py", "index.html", "takeover.py", "empty.db", "__main__.py", "external.py", "core/harness.py",
                  "core/sections.json", "client"} | {f"core/{m}.py" for m in PORTABLE_CORE}
CLIENT_FILES = {"codex": set(), "trae": {"trae_hook.py"}, "dsh": set()}

def verify_portable(archive, client):
    with ZipFile(archive) as bundle:
        files = {f for f in bundle.namelist() if not f.startswith("lib/")}
        if files != PORTABLE_FILES | CLIENT_FILES[client]:
            raise ValueError("通用插件文件清单不匹配")
        for f in files - {"empty.db"}:
            source = bundle.read(f).decode("utf8")
            if any(word in source for word in ("个人档案", "主人", "私人档案", "身份延续", "网页人格",
                                               "人格设定", "identity_panel", "identity_home", "LOCAL_IDENTITY", "?identity=")):
                raise ValueError(f"通用插件包含本机专属内容 {f}")

seen = set()

def dependency(name):
    dist = distribution(name)
    key = dist.metadata["Name"].lower()
    if key in seen:
        return
    seen.add(key)
    for req in map(Requirement, dist.requires or []):
        if not req.marker or req.marker.evaluate():
            dependency(req.name)
    for entry in dist.files or []:
        path = Path(dist.locate_file(entry)).resolve()
        if not path.is_relative_to(site) or not path.is_file() or path.suffix == ".pyc":
            continue
        rel = path.relative_to(site)
        if rel.name in {"direct_url.json", "uv_cache.json", "uv_build.json"}:
            continue
        if rel.parts[0] in ("pythonwin", "win32com", "win32comext", "isapi"):
            continue
        if key == "pywin32" and rel.parts[0] == "win32" and rel.parts[1] in ("test","Demos"):
            continue
        z.write(path, "lib/"+rel.as_posix())


import sqlite3,tempfile,shutil
from contextlib import closing
with tempfile.TemporaryDirectory(dir=out) as tmp:
    seed=Path(tmp)/'empty.db'
    with closing(sqlite3.connect(seed)) as c:
        c.execute("PRAGMA secure_delete=ON")
        c.executescript((plus/'schema.sql').read_text('utf8'))
        for (table,) in c.execute("select name from sqlite_master where type='table'"):
            if c.execute(f'select count(*) from "{table}"').fetchone()[0]:raise ValueError(table)
        if c.execute("PRAGMA freelist_count").fetchone()[0]:
            raise ValueError("空库存在未使用的数据页")
    common=Path(tmp)/'base.pyz'
    with ZipFile(common,'w',ZIP_DEFLATED,compresslevel=2) as z:
        z.write(seed,'empty.db')
        z.write(plus/'standalone.py','__main__.py')
        z.write(plus/'external.py','external.py')
        z.write(plus/'index.html','index.html')
        for name in ['harness',*PORTABLE_CORE]:
            path=plus/'core'/(name+'.py')
            compile(path.read_text('utf8'),name+'.py','exec')
            z.write(path,'core/'+path.name)
        z.write(plus/'core/sections.json','core/sections.json')
        for name in ('mcp','cryptography','jieba','pywin32'):dependency(name)
    for name in ('codex','dsh','trae'):
        if len(sys.argv)>1 and name not in sys.argv[1:]:continue
        target=plus/('TRAE' if name=='trae' else name)/'memory.pyz'
        archive=Path(tmp)/(name+'.pyz')
        shutil.copyfile(common,archive)
        with ZipFile(archive,'a',ZIP_DEFLATED) as z:
            z.writestr('client',name)
            z.write(plus/'takeover.py','takeover.py')
            if name=='trae':z.write(plus/'trae_hook.py','trae_hook.py')
            z.write(plus/'dsh/read.cjs','dsh/read.cjs')
            z.write(plus/'sync_worker.py','sync_worker.py')
        verify_portable(archive, name)
        archive.replace(target)
        print(name,target.stat().st_size)

