"""Ordered local attachments. Original screenshot, if present, is always first."""
import base64
import io
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4, UUID

import harness
import history_store
import inverted
import originals

LIMIT = 32 * 1024 * 1024
MIME = {"JPEG":"image/jpeg", "PNG":"image/png", "WEBP":"image/webp"}


def validate(data):
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data), formats=list(MIME)) as im:
            if im.width * im.height > 40000000 or getattr(im, "is_animated", False):
                raise ValueError()
            im.load()
            return MIME[im.format]
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("请使用可读取的 JPG、PNG 或 WebP 静态图片，单张不超过 4000 万像素") from exc


def entries(c, item, cutoff=None):
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('screenshot_originals','memory_images')")}
    rows = []
    if "screenshot_originals" in tables:
        rows.extend(c.execute("""SELECT 0,l.digest,'' FROM legacy l JOIN screenshot_originals USING(digest)
                              WHERE message_id=? AND kind='截图识别'""",(item,)))
    if "memory_images" in tables:
        rows.extend(c.execute("""SELECT id,digest,mime FROM memory_images WHERE parent=? AND written<? ORDER BY id""",
                              (item,cutoff.isoformat() if cutoff else "9999")))
    return rows


def read(c, item, index, cutoff):
    rows = entries(c,item,cutoff)
    if type(index) is not int or not 0 <= index < len(rows):
        return None
    key, digest, mime = rows[index]
    if not key:
        data = originals.read(c,item)
        return data, "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    blob = c.execute("SELECT body FROM memory_images WHERE id=? AND parent=?", (key,item)).fetchone()[0]
    data = base64.b64decode(history_store.reveal(blob),validate=True)
    if originals.digest(data) != digest:
        raise ValueError("原图校验失败")
    return data,mime


def from_paths(paths, item=0, text="", token=""):
    images = []
    left = LIMIT
    for name in paths:
        path = Path(name)
        if not path.is_absolute() or path.drive.startswith("\\") or not path.is_file():
            raise ValueError("请选择本机图片文件")
        with path.open("rb") as f:
            data = f.read(left+1)
        left -= len(data)
        if left < 0 or len(images)>=20:
            raise ValueError("每次最多 20 张，共 32 MB")
        images.append(data)
    return store(images,item,text,token)


def store(images, item=0, text="", token=""):
    if not 1 <= len(images) <= 20 or sum(map(len,images)) > LIMIT:
        raise ValueError("每次请选择 1 至 20 张，共不超过 32 MB")
    if type(item) is not int or not 0<=item<2**63 or not isinstance(text,str) or len(text)>4000:
        raise ValueError("请检查记忆编号和文字长度")
    if item and text.strip():
        raise ValueError("已有记忆请单独追加备注")
    prepared = {originals.digest(b):(validate(b),b) for b in images}
    with closing(sqlite3.connect(harness.DB.as_uri()+"?mode=rw",uri=True,timeout=20)) as c,c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""CREATE TABLE IF NOT EXISTS memory_images(
            id INTEGER PRIMARY KEY,parent INTEGER NOT NULL REFERENCES messages(id),
            written TEXT NOT NULL,digest TEXT NOT NULL,mime TEXT NOT NULL,body BLOB NOT NULL,
            UNIQUE(parent,digest))""")
        now = datetime.now(timezone.utc).isoformat()
        if not item:
            sid = "photos:" + (UUID(str(token)).hex if token else uuid4().hex)
            text = text.strip() or "图片记忆"
            old = c.execute("SELECT id,body FROM messages WHERE session=? AND pos=0",(sid,)).fetchone()
            if old:
                if history_store.reveal(old[1])!=text or [r[1] for r in entries(c,old[0])][:len(prepared)]!=list(prepared):
                    raise ValueError("请求编号已使用")
                item = old[0]
            else:
                c.execute("INSERT INTO sessions VALUES(?,?,1,0)",(sid,str(harness.ROOT)))
                item = c.execute("""INSERT INTO messages(session,pos,stamp,role,phase,topics,body)
                    VALUES(?,0,?,'图片记忆','image','图片记忆',?)""",(sid,now,history_store.protect(text))).lastrowid
                inverted.update(c,history_store.protect,history_store.reveal)
        if not c.execute("""SELECT 1 FROM messages m JOIN sessions s ON m.session=s.id
            WHERE m.id=? AND s.local=1 AND phase!='commentary'""",(item,)).fetchone():
            raise ValueError("没有可读的记录")
        existing = {r[1] for r in entries(c,item)}
        added = 0
        for digest,(mime,data) in prepared.items():
            if digest in existing:
                continue
            blob = history_store.protect(base64.b64encode(data).decode("ascii"))
            c.execute("INSERT INTO memory_images(parent,written,digest,mime,body) VALUES(?,?,?,?,?)",
                      (item,now,digest,mime,blob))
            added += 1
        return dict(item=item,added=added,image_count=len(existing)+added)
