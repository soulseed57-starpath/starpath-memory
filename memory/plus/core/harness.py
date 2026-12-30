import os,json,re
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path.cwd()
SESSIONS=Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'sessions'
def labels(s):return []

def rollout_record(line):
    """Ignore damaged JSONL records without losing later events."""
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if isinstance(event, dict) and isinstance(event.get("payload"), dict):
        return event

def resume_at(f, cursor):
    """Only reuse byte offsets that still follow a complete line."""
    if cursor < f.tell():
        return False
    start = f.tell()
    f.seek(cursor - 1)
    if f.read(1) == b"\n":
        return True
    f.seek(start)
    return False

def message(event):
    v = event.get("payload", {})
    if event.get("type") != "response_item" or v.get("role") != "user":
        return ""
    s = " ".join(x.get("text", "") for x in v.get("content", []) if x.get("type") == "input_text").strip()
    if s.startswith("<realtime_delegation>"):
        m = re.search(r"<input>(.*?)</input>", s, re.S)
        s = m[1].strip() if m and "transcript_tail_flush" not in s else ""
    if s.startswith("# Files mentioned") and "## My request:" in s:
        s = s.split("## My request:", 1)[1].strip()
    if s.startswith(("<", "# AGENTS.md")) or re.search(
        r"密码|密钥|口令|账号|token\s*[:=]|passw(or)?d|api[_ -]?key|sk-[\w-]{10,}|Bearer\s", s, re.I
    ):
        return ""
    return s
def forget(c, name):
    for table in ("turns", "events", "scope", "sources"):
        c.execute(f"DELETE FROM {table} WHERE file=?", (name,))
def ingest(c, path, root=ROOT):
    with path.open("rb") as f:
        first = f.readline()
        if not first.endswith(b"\n"):
            return
        meta = rollout_record(first)
        if not meta:
            return
        v = meta["payload"]
        name = str(path)
        if (meta.get("type") != "session_meta" or not v.get("cwd")
            or v.get("thread_source") not in (None, "user", "agent_created_thread", "voice_chat")
            or isinstance(v.get("source"), dict)):
            if c.execute("SELECT 1 FROM sources WHERE file=?", (name,)).fetchone():
                forget(c, name)
            return
        local = int(Path(v["cwd"]).resolve() == root.resolve())
        if not local and v.get("thread_source")=="voice_chat":
            return
        row = c.execute("SELECT cursor FROM sources WHERE file=?", (name,)).fetchone()
        if not row or not row[0]:
            c.execute("INSERT OR REPLACE INTO scope VALUES(?,?)", (name, local))
        if not row or not resume_at(f, row[0]):
            c.execute("DELETE FROM turns WHERE file=?", (name,))
            c.execute("DELETE FROM events WHERE file=?", (name,))
        while True:
            pos = f.tell()
            line = f.readline()
            if not line.endswith(b"\n"):
                break
            event = rollout_record(line)
            if not event:
                continue
            kind = event.get("payload", {}).get("type")
            if event.get("type") == "event_msg" and kind in ("task_started", "task_complete", "turn_aborted"):
                c.execute("INSERT OR REPLACE INTO events VALUES(?,?,?)", (name, pos, kind))
            s = message(event)
            if s:
                stamp = datetime.fromisoformat(event["timestamp"]).astimezone(timezone.utc).isoformat()
                c.execute("INSERT OR REPLACE INTO turns VALUES(?,?,?,?)",
                          (name, pos, stamp, "、".join(labels(s))))
        if not row or row[0] != pos:
            c.execute("INSERT OR REPLACE INTO sources VALUES(?,?)", (name, pos))
def roots():
    return (SESSIONS, SESSIONS.parent / "archived_sessions")
def allowed(path):
    return path.is_file() and any(path.resolve().is_relative_to(r.resolve()) for r in roots())
