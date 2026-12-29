"""One local writer per shared store. Catch up on startup and after interrupted writes."""
import json, os, sqlite3, subprocess, sys, time, shutil
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import harness, history_store as history

BASE=Path(__file__).resolve().parent

def ingest(c,result,project):
    if result.get("skip"):
        return 0
    h=result["header"]
    sid="dsh:"+h["id"]
    cwd=Path(h["cwd"]).resolve()
    local=int(cwd==project.resolve())
    if not local:return 0
    c.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,?,0)",(sid,str(cwd),local))
    added=0
    for pos,stamp,phase,text in result["rows"]:
        role="user" if phase=="user" else "assistant"
        if c.execute("SELECT 1 FROM messages WHERE session=? AND pos=?",(sid,pos)).fetchone():
            continue
        pair=history.visible(dict(type="response_item",payload=dict(role=role,phase=phase,content=[
            dict(type="input_text" if role=="user" else "output_text",text=text)])))
        if not pair: continue
        stamp=datetime.fromisoformat(stamp).astimezone(timezone.utc).isoformat()
        c.execute("INSERT INTO messages(session,pos,stamp,role,phase,topics,body) VALUES(?,?,?,?,?,?,?)",
                  (sid,pos,stamp,role,phase,"、".join(harness.labels(pair[1])),history.protect(pair[1])))
        added+=1
    return added

def dsh_sync(folder,project,db):
    if not folder.is_dir():return 0,0
    node=shutil.which("node.exe")
    if not node:raise RuntimeError("NodeMissing")
    failures=added=0
    with closing(sqlite3.connect(db,timeout=30)) as c:
        c.execute("CREATE TABLE IF NOT EXISTS dsh_import(path TEXT PRIMARY KEY,size INTEGER,mtime INTEGER)")
        known={k:(size,ts) for k,size,ts in c.execute("SELECT * FROM dsh_import")}
        pending=[]
        for path in folder.rglob("*.jsonl.zstd"):
            if not path.resolve().is_relative_to(folder.resolve()):continue
            stat=path.stat()
            if known.get(str(path))!=(stat.st_size,stat.st_mtime_ns):
                pending.append((str(path),stat.st_size,stat.st_mtime_ns))
        for start in range(0,len(pending),16):
            batch=pending[start:start+16]
            r=subprocess.run([node,BASE/"dsh/read.cjs",str(project.resolve())],input=json.dumps([x[0] for x in batch]).encode(),
                             capture_output=True,check=True,timeout=90,creationflags=0x08000000)
            for entry,line in zip(batch,r.stdout.splitlines(),strict=True):
                result=json.loads(line)
                if result.get("error"):
                    failures+=1
                    continue
                with c:
                    n=ingest(c,result,project)
                    c.execute("INSERT OR REPLACE INTO dsh_import VALUES(?,?,?)",entry)
                added+=n
    return added,failures

