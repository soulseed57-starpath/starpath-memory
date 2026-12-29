"""Private originals keyed by the existing legacy content hash."""
import base64
import hashlib
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import harness
import history_store


def digest(data):
    return hashlib.sha256(data).hexdigest().upper()


def save(c, key, data, protect):
    if digest(data) != key:
        raise ValueError("原图内容已变化")
    c.execute("""CREATE TABLE IF NOT EXISTS screenshot_originals(
        digest TEXT PRIMARY KEY REFERENCES legacy(digest), body BLOB NOT NULL)""")
    if not c.execute("SELECT 1 FROM screenshot_originals WHERE digest=?", (key,)).fetchone():
        body = protect(base64.b64encode(data).decode("ascii"))
        c.execute("INSERT INTO screenshot_originals VALUES(?,?)", (key, body))


def read(c, item):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='screenshot_originals'").fetchone():
        return None
    row = c.execute("""SELECT l.digest,o.body FROM legacy l
        JOIN screenshot_originals o USING(digest)
        WHERE l.message_id=? AND l.kind='截图识别'""", (item,)).fetchone()
    if not row:
        return None
    data = base64.b64decode(history_store.reveal(row[1]), validate=True)
    if digest(data) != row[0]:
        raise ValueError("原图校验失败")
    return data


def backfill(folder):
    files = [p for p in folder.rglob("*") if p.suffix.lower() in {".jpg",".jpeg",".png"} and p.is_file()]
    if not files:
        raise ValueError("没有找到原图")
    with closing(sqlite3.connect(harness.DB.as_uri()+"?mode=rw", uri=True, timeout=20)) as c, c:
        matched = dict(c.execute("SELECT digest,message_id FROM legacy WHERE kind='截图识别'"))
        seen = set()
        c.execute("BEGIN IMMEDIATE")
        for path in files:
            data = path.read_bytes()
            key = digest(data)
            if key not in matched:
                raise ValueError("存在尚未导入的截图，已取消本次写入")
            save(c, key, data, history_store.protect)
            if read(c, matched[key]) != data:
                raise ValueError("原图回读不一致")
            seen.add(key)
        print("files",len(files),"verified",len(seen),"remaining",len(matched.keys()-seen))


if __name__ == "__main__":
    backfill(Path(sys.argv[1]))
