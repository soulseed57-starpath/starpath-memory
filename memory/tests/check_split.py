"""Exercise portable sources without a host tree, and the packaged offline UI."""
from pathlib import Path
import tempfile,shutil,subprocess,hashlib,json,time
from zipfile import ZipFile
from playwright.sync_api import sync_playwright

host=Path(__file__).resolve().parents[1]
src=host/"plus"
python=src/".venv/Scripts/python.exe"
before=hashlib.sha256((src/"index.html").read_bytes()).digest()
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)/"plus"
    shutil.copytree(src,base,ignore=shutil.ignore_patterns(".venv","__pycache__","*.pyz","*.db"))
    assert not (base.parent/"core").exists()
    subprocess.run([python,"-I","-X","utf8",base/"build_package.py"],cwd=base,check=True)
    assert before==hashlib.sha256((src/"index.html").read_bytes()).digest()
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel="chrome")
        p=b.new_page()
        for client in ("codex","dsh","TRAE"):
            with ZipFile(base/client/"memory.pyz") as z:
                assert z.read("index.html")== (src/"index.html").read_bytes()
                assert z.read("core/association.py")== (src/"core/association.py").read_bytes()
                z.extract("index.html",base/client)
            snapshot=dict(project="示例工程",client=client.lower(),updated=int(time.time()*1000),
                          groups=[dict(id="current",title="我的待办",lines=["检查地图缩放"]),
                                  dict(id="history",title="经验",lines=["校验尺寸"])])
            (base/"panel-data.js").write_text("showMemory("+json.dumps(snapshot)+");","ascii")
            p.goto((base/client/"index.html").as_uri())
            p.wait_for_selector("#current pre",timeout=5000)
            assert not p.locator("#self,canvas").count()
            assert client.upper() in p.locator("#project").inner_text()
            for _ in range(2):
                assert "地图缩放" in p.locator("#current").inner_text()
                assert "校验尺寸" in p.locator("#history").inner_text()
                p.fill("#q","尺寸")
                assert "地图缩放" not in p.locator("#current").inner_text()
                p.fill("#q","")
                assert "地图缩放" in p.locator("#current").inner_text()
            print(client,"standalone UI OK")
        b.close()
