import sys, json, sqlite3, subprocess
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"plus"))
import sync_worker as w

def frame(event):
    return subprocess.run(["node","-e","process.stdout.write(require('node:zlib').zstdCompressSync(require('node:fs').readFileSync(0)))"],input=json.dumps(event).encode(),capture_output=True,check=True).stdout

def test_archive(tmp_path,monkeypatch):
    db=tmp_path/"data.db"
    monkeypatch.setattr(w.harness,"DB",db,raising=False)
    monkeypatch.setattr(w.history,"protect",str.encode)
    monkeypatch.setattr(w.history,"reveal",bytes.decode)
    c=sqlite3.connect(db)
    c.executescript((Path(w.__file__).parent/'schema.sql').read_text('utf8'))
    c.commit()
    w.history.archive()
    src=tmp_path/"sessions"
    src.mkdir()
    f=src/"case.v4.jsonl.zstd"
    header=frame(dict(type="session",id="foo",cwd=str(tmp_path)))
    msg=lambda kind:frame(dict(type="user/message",seq=2,time=1700000000000,data=dict(source=dict(kind=kind),content=[dict(type="text",text="测试问题")])))
    answer=frame(dict(type="assistant/message",seq=3,time=1700000001000,data=dict(message=dict(content=[dict(type="reasoning",text="not included"),dict(type="text",text="测试回答")]))))
    f.write_bytes(header+msg("runtime-context")+msg("user")+answer[:-5])
    sync=lambda:w.dsh_sync(src,tmp_path,db)
    assert sync()==(0,1)
    f.write_bytes(header+msg("runtime-context")+msg("user")+answer)
    assert sync()==(2,0)
    assert sync()==(0,0)
    w.history.archive()
    assert c.execute("select count(*) from qa_turns").fetchone()==(1,)
    assert [x[0].decode() for x in c.execute("select body from messages order by pos")]==["测试问题","测试回答"]
    f.write_bytes(f.read_bytes()+frame(dict(type="user/message",seq=5,time=1700000003000,data=dict(source=dict(kind="user"),content=[dict(type="text",text="新问题")]))))
    assert sync()==(1,0)
    w.history.archive()
    assert c.execute("select count(*) from qa_pending").fetchone()==(1,)
    c.close()
