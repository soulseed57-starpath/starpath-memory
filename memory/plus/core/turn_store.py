"""Local QA projections. Caller owns the SQLite write transaction and DPAPI keys."""
import base64
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from itertools import groupby


def final_text(c, reveal, turn):
    """Summarize the actual final message, keeping the full transcript searchable."""
    answer = turn["answer"]
    if not answer.startswith("【第") or "\n【最终回答】" not in answer:
        return answer
    row = c.execute("""SELECT body FROM messages WHERE id=? AND role='assistant'
                       AND phase IN ('assistant','final_answer')""", (turn["sources"][-1],)).fetchone()
    if not row:
        return ""
    final = reveal(row[0])
    return final if final == answer or answer.endswith("\n【最终回答】" + final) else ""


def _schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS qa_turns(
        id TEXT PRIMARY KEY, session TEXT, seq INTEGER, stamp TEXT, finished TEXT,
        source INTEGER, body BLOB, UNIQUE(session,seq))""")
    c.execute("""CREATE TABLE IF NOT EXISTS qa_pending(
        session TEXT, source INTEGER, pos INTEGER, role TEXT, PRIMARY KEY(session,pos))""")
    c.execute("""CREATE TABLE IF NOT EXISTS qa_cache(
        session TEXT PRIMARY KEY, signature BLOB, n INTEGER)""")
    c.execute("CREATE TABLE IF NOT EXISTS qa_snapshot(size INTEGER, modified INTEGER)")
    c.execute("CREATE TABLE IF NOT EXISTS qa_encoded(id TEXT PRIMARY KEY, signature BLOB, line BLOB)")


def _path(db):
    return db.parent / ("archive" if db.parent.name=="data" else "data") / "turns.jsonl"


def _rows(c):
    screens = c.execute("SELECT 1 FROM sqlite_master WHERE name='dialogue_messages'").fetchone()
    sql = """SELECT m.session AS sid,m.pos,m.id,m.stamp,CASE WHEN m.phase='commentary' THEN 'progress' ELSE m.role END,m.body
        FROM messages m JOIN sessions s ON s.id=m.session
        WHERE s.local=1 AND m.role IN ('user','assistant')
        AND m.phase IN ('user','assistant','final_answer','commentary') AND m.session NOT LIKE 'legacy:%'"""
    if screens:
        sql += """ UNION ALL SELECT 'screenshot:'||m.id,d.sequence,m.id,m.stamp,
            CASE d.speaker WHEN '用户' THEN 'user' WHEN '助手' THEN 'assistant' ELSE 'unknown' END,d.body
            FROM dialogue_messages d JOIN messages m ON d.parent=m.id
            JOIN sessions s ON s.id=m.session WHERE s.local=1 AND m.role='截图识别'"""
    return c.execute(sql + " ORDER BY 1,2")


def _utc(value):
    # Undated screenshots must stay undated.
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat() if value else ""


def _assemble(c, sid, rows, protect, reveal):
    question = []
    seq = 0

    def pending(items):
        c.executemany("INSERT INTO qa_pending VALUES(?,?,?,?)",
                      ((sid, r[2], r[1], r[4]) for r in items))

    for role, run in groupby(rows, key=lambda r: r[4]):
        parts = list(run)
        if role == "user" and sid.startswith("trae:live:") and len(parts)>1:
            # A new TRAE submit replaces the pending prompt of an interrupted turn.
            pending(parts[:-1])
            parts=parts[-1:]
        if role == "user" or (role == "progress" and question):
            question.extend(parts)
            continue
        if role != "assistant" or not question:
            pending(question + parts)
            question = []
            continue
        # Codex emits one final_answer per request. Extra finals may be retries.
        answer = parts if sid.startswith("screenshot:") else parts[:1]
        pending(parts[len(answer):])
        first = question[0]
        seq += 1
        key = f"{sid}:{first[1]}"
        digest = hashlib.sha256(str(seq).encode())
        for r in question + answer:
            digest.update(json.dumps(r[1:5]).encode())
            digest.update(r[5])
        signature = digest.digest()
        if c.execute("SELECT 1 FROM qa_encoded WHERE id=? AND signature=? AND EXISTS "
                     "(SELECT 1 FROM qa_turns WHERE id=?)", (key,signature,key)).fetchone():
            question = []
            continue
        questions, progress = [], []
        for r in question:
            if r[4] == "user":
                questions.append(reveal(r[5]))
            else:
                progress.append(f"【第{len(questions)}段输入后的进度】" + reveal(r[5]))
        final = "\n".join(reveal(r[5]) for r in answer)
        if progress:
            final = "\n".join([*progress, "【最终回答】" + final])
        payload = dict(question="\n".join(questions), answer=final,
                       sources=list(dict.fromkeys(r[2] for r in question + answer)))
        c.execute("DELETE FROM qa_turns WHERE id=? OR (session=? AND seq=?)", (key,sid,seq))
        c.execute("INSERT INTO qa_turns VALUES(?,?,?,?,?,?,?)",
                  (key, sid, seq, _utc(first[3]), _utc(answer[-1][3]),
                   first[2], protect(json.dumps(payload, ensure_ascii=False))))
        c.execute("INSERT OR REPLACE INTO qa_encoded VALUES(?,?,NULL)",(key,signature))
        question = []
    pending(question)
    c.execute("DELETE FROM qa_turns WHERE session=? AND seq>?", (sid,seq))


def _mark(c, path):
    stat = path.stat()
    c.execute("DELETE FROM qa_snapshot")
    c.execute("INSERT INTO qa_snapshot VALUES(?,?)", (stat.st_size, stat.st_mtime_ns))


def _publish(c, path, protect):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = out.name
    try:
        with open(tmp, "wb") as out:
            c.execute("DELETE FROM qa_encoded WHERE id NOT IN (SELECT id FROM qa_turns)")
            for row in c.execute("SELECT t.*,e.line FROM qa_turns t LEFT JOIN qa_encoded e USING(id) ORDER BY session,seq"):
                if row[7]:
                    out.write(row[7])
                    continue
                # Encrypt metadata as well. The body is already protected by DPAPI.
                data = json.dumps([*row[:6], base64.b64encode(row[6]).decode()])
                line = {"v": 1, "dpapi": base64.b64encode(protect(data)).decode()}
                encoded = (json.dumps(line) + "\n").encode()
                out.write(encoded)
                c.execute("UPDATE qa_encoded SET line=? WHERE id=?", (encoded,row[0]))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        _mark(c, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def rebuild(c, db, protect, reveal):
    """Restore the complete-turn projection only. Leave original events untouched."""
    _schema(c)
    path = _path(db)
    c.execute("SAVEPOINT restore_qa")
    try:
        c.execute("DELETE FROM qa_turns")
        c.execute("DELETE FROM qa_cache")
        c.execute("DELETE FROM qa_encoded")
        with path.open("rb") as f:
            for raw in f:
                line = json.loads(raw)
                if line["v"] != 1 or not raw.endswith(b"\n"):
                    raise ValueError("无效的问答存档行")
                row = json.loads(reveal(base64.b64decode(line["dpapi"], validate=True)))
                row[6] = base64.b64decode(row[6], validate=True)
                c.execute("INSERT INTO qa_turns VALUES(?,?,?,?,?,?,?)", row)
        _mark(c, path)
    except Exception:
        c.execute("ROLLBACK TO restore_qa")
        raise
    finally:
        c.execute("RELEASE restore_qa")


def sync(c, db, protect, reveal):
    """Reconcile encrypted source runs. A rollback after replace invalidates the file marker."""
    _schema(c)
    path = _path(db)
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='messages'").fetchone():
        if path.exists():
            rebuild(c, db, protect, reveal)
        return
    previous = {sid: (sig, n) for sid, sig, n in c.execute("SELECT * FROM qa_cache")}
    counts = dict(c.execute("SELECT session,count(*) FROM qa_turns GROUP BY session"))
    stale = set(previous) | set(counts) | {r[0] for r in c.execute("SELECT DISTINCT session FROM qa_pending")}
    dirty = True
    if path.exists():
        stat = path.stat()
        dirty = not c.execute("SELECT 1 FROM qa_snapshot WHERE size=? AND modified=?",
                              (stat.st_size, stat.st_mtime_ns)).fetchone()

    def clear(sid):
        for table in ("qa_turns", "qa_cache", "qa_pending"):
            c.execute(f"DELETE FROM {table} WHERE session=?", (sid,))

    for sid, group in groupby(_rows(c), key=lambda r: r[0]):
        stale.discard(sid)
        rows = list(group)
        digest = hashlib.sha256()
        if sid.startswith("trae:live:"):
            digest.update(b"trae-one-submit-per-answer-v2")
        for row in rows:
            digest.update(json.dumps(row[1:5]).encode())
            digest.update(row[5])
        signature = digest.digest()
        if previous.get(sid) == (signature, counts.get(sid, 0)):
            continue
        c.execute("DELETE FROM qa_pending WHERE session=?", (sid,))
        c.execute("DELETE FROM qa_cache WHERE session=?", (sid,))
        _assemble(c, sid, rows, protect, reveal)
        n = c.execute("SELECT count(*) FROM qa_turns WHERE session=?", (sid,)).fetchone()[0]
        c.execute("INSERT INTO qa_cache VALUES(?,?,?)", (sid, signature, n))
        dirty = True
    for sid in stale:
        clear(sid)
    if dirty or stale:
        _publish(c, path, protect)
