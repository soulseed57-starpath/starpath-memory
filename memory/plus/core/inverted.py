"""SQLite inverted file. Local account wraps a random key, not a plaintext vocabulary."""
import hashlib
import json
import hmac
import os
import re
from collections import Counter
import jieba
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from ranking import normalize, STOP, tokens

SKIP=STOP|set("自己 用户 今天 不会 现在 可以 这个 一个 那些 这些 已经 没有 什么 真的 一次 一直 然后 还是 所以 因为 只要 不是 觉得 就是 才能 如果 这么 这样 这样子 但是 怎么 那么 看到 需要 这是 时候 一起 这样 多少 已知 这里 哪里 永远 不要 可能 只是 每次 非常 能够 那种 明白 知道 每个 时间 里面 任何 一样 这种 终于 所有 其实 那些 不能 还有 怎么样 之后 你的 我们 不再 我会 做到 自己 事情 比如 起来 真正 对于 他们 说话 只有 是否 继续 直接 使用 生成 内容 记录 进行 完全 对话 可以 现在 每次 一定 直接 为什么 什么 这么 那个 已经 有些 过来 那里".split())


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS search_config(id INTEGER PRIMARY KEY,wrapped BLOB);
    CREATE TABLE IF NOT EXISTS memory_briefs(
        parent INTEGER PRIMARY KEY REFERENCES messages(id), body BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS image_readings(
        revision INTEGER PRIMARY KEY, parent INTEGER NOT NULL REFERENCES messages(id),
        created TEXT NOT NULL, body BLOB NOT NULL);
    CREATE INDEX IF NOT EXISTS image_versions ON image_readings(parent,revision);
    CREATE VIEW IF NOT EXISTS readable_messages AS
        SELECT id,session,pos,stamp,role,phase,topics,
            COALESCE((SELECT body FROM image_readings WHERE parent=m.id
                      ORDER BY revision DESC LIMIT 1),m.body) AS body
        FROM messages m;
    CREATE TABLE IF NOT EXISTS vocabulary(term BLOB PRIMARY KEY,label BLOB NOT NULL) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS postings(term BLOB,parent INTEGER,ref INTEGER,
        PRIMARY KEY(term,parent,ref)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS postings_by_memory ON postings(parent,term,ref);
    CREATE TABLE IF NOT EXISTS search_pending(parent INTEGER,ref INTEGER,PRIMARY KEY(parent,ref));
    CREATE TRIGGER IF NOT EXISTS queue_message AFTER INSERT ON messages WHEN new.phase!='commentary'
        BEGIN INSERT OR IGNORE INTO search_pending VALUES(new.id,0); END;
    CREATE TRIGGER IF NOT EXISTS queue_note AFTER INSERT ON reflections
        BEGIN INSERT OR IGNORE INTO search_pending VALUES(new.parent,new.id); END;
    """)


def code(key,term):
    return hmac.digest(key,term.encode(),"sha256")[:16]


def brief(c,parent,blob,reveal):
    row=c.execute("SELECT body FROM memory_briefs WHERE parent=?",(parent,)).fetchone()
    if row:
        data=json.loads(reveal(row[0]))
        if data["version"]==hashlib.sha256(blob).hexdigest():
            return data["title"],data["summary"]
    return None


def save_brief(c,parent,title,summary,protect):
    blob,=c.execute("SELECT body FROM readable_messages WHERE id=? AND role='截图识别'",(parent,)).fetchone()
    payload=dict(title=title,summary=summary,version=hashlib.sha256(blob).hexdigest())
    c.execute("INSERT OR REPLACE INTO memory_briefs VALUES(?,?)",(parent,protect(json.dumps(payload,ensure_ascii=False))))
    c.execute("DELETE FROM postings WHERE parent=? AND ref=0",(parent,))
    c.execute("INSERT OR IGNORE INTO search_pending VALUES(?,0)",(parent,))


def update(c,protect,reveal):
    row=c.execute("SELECT wrapped FROM search_config WHERE id=1").fetchone()
    if row and not c.execute("SELECT 1 FROM search_pending LIMIT 1").fetchone():
        return
    if not row:
        key=os.urandom(32)
        c.execute("INSERT INTO search_config VALUES(1,?)",(protect(key.hex()),))
        c.execute("INSERT OR IGNORE INTO search_pending SELECT id,0 FROM messages WHERE phase!='commentary'")
        c.execute("INSERT OR IGNORE INTO search_pending SELECT parent,id FROM reflections")
    else:
        key=bytes.fromhex(reveal(row[0]))
    cipher=AESGCM(key)
    for parent,ref in c.execute("SELECT parent,ref FROM search_pending").fetchall():
        if ref:
            note=json.loads(reveal(c.execute("SELECT body FROM reflections WHERE id=?",(ref,)).fetchone()[0]))
            text=note["reason"]+" "+note["thought"]
        else:
            body,role,topics,phase=c.execute("SELECT body,role,topics,phase FROM readable_messages WHERE id=?",(parent,)).fetchone()
            text=(role+" "+topics+" " if phase=="legacy" else "")+reveal(body)
            if role=="截图识别":
                text+=" "+" ".join(brief(c,parent,body,reveal) or ())
        text=normalize(text)
        terms=set(re.findall(r"[a-z0-9_]+",text))
        terms.update(w for w in jieba.cut_for_search(text) if re.fullmatch(r"[\u3400-\u9fff]+",w))
        terms.update(re.findall(r"[\u3400-\u9fff]",text))
        terms.update(re.findall(r"(?=([\u3400-\u9fff]{2}))",text))
        candidates={w for w,tag in tagged(text) if tag.startswith(("n","vn")) and w not in SKIP
                    and 2<=len(w)<=8 and re.fullmatch(r"[\u4e00-\u9fff]+",w) and tokens(w)==(w,)}
        terms.update(candidates)
        entries=[]
        for word in candidates:
            nonce=os.urandom(12)
            ident=code(key,word)
            entries.append((ident,nonce+cipher.encrypt(nonce,word.encode(),ident)))
        c.executemany("INSERT OR IGNORE INTO vocabulary VALUES(?,?)",entries)
        c.executemany("INSERT OR IGNORE INTO postings VALUES(?,?,?)",((code(key,w),parent,ref) for w in terms))
        c.execute("DELETE FROM search_pending WHERE parent=? AND ref=?",(parent,ref))


def tagged(text):
    import jieba.posseg
    return jieba.posseg.cut(text,HMM=False)


def candidates(c,reveal,scope,params,words,cutoff,order,limit,offset,suggest,sort=''):
    key=bytes.fromhex(reveal(c.execute("SELECT wrapped FROM search_config WHERE id=1").fetchone()[0]))
    timefilter=""
    timeargs=()
    if cutoff:
        scope+=" AND stamp!='' AND stamp<? "
        params+= (cutoff.isoformat(),)
        timefilter=" AND (p.ref=0 OR EXISTS(SELECT 1 FROM reflections r WHERE r.id=p.ref AND r.written<?))"
        timeargs=(cutoff.isoformat(),)
    if words:
        marks=",".join("?" for _ in words)
        match=f" JOIN (SELECT parent,count(DISTINCT term) AS score FROM postings p WHERE term IN ({marks}){timefilter} GROUP BY parent) hits ON hits.parent=m.id "
        scope=scope.replace("WHERE (s.local",match+"WHERE (s.local")
        params=tuple(code(key,w) for w in words)+timeargs+params
    total=c.execute("SELECT count(*) "+scope,params).fetchone()[0]
    rank="score DESC," if words else ""
    if sort:
        if sort not in ("time","-time","score","-score"):
            raise ValueError("不支持的排序")
        if sort.endswith("time"):
            rank=""
            order="DESC" if sort.startswith("-") else "ASC"
        elif words:
            rank="score DESC," if sort.startswith("-") else "score ASC,"
    sql="SELECT m.id,stamp,role,topics,body,project,session,phase "+scope+f" ORDER BY {rank}(stamp=''), stamp {order},m.id {order} LIMIT ? OFFSET ?"
    rows=c.execute(sql,(*params,limit,offset)).fetchall()
    tags=[]
    if suggest and total:
        sql="""SELECT p.term,count(DISTINCT p.parent) freq,v.label FROM postings p
               JOIN vocabulary v ON v.term=p.term JOIN (SELECT m.id """+scope+""") found ON found.id=p.parent
               WHERE 1=1 """+timefilter+""" GROUP BY p.term ORDER BY freq DESC,p.term LIMIT ?"""
        cipher=AESGCM(key)
        for term,freq,blob in c.execute(sql,params+timeargs+(min(50,suggest)+len(words),)):
            label=cipher.decrypt(blob[:12],blob[12:],term).decode()
            if label not in words:
                tags.append(dict(word=label,count=freq))
                if len(tags)>=suggest:break
    return rows,total,tags
