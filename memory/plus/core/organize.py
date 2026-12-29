"""Private append-only topic and work-log decisions. Never mutate source turns."""
from contextlib import closing
from datetime import datetime,timezone
import json
import sqlite3
import re
import harness
from ranking import normalize
import jieba

def schema(c):
    c.execute("CREATE TABLE IF NOT EXISTS qa_decisions(revision INTEGER PRIMARY KEY,stamp TEXT NOT NULL,body BLOB NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS qa_embedding(id TEXT PRIMARY KEY,version TEXT,body BLOB)")


def state(c,reveal,cutoff=None):
    revision=0
    edits={}
    history=[]
    for revision,stamp,blob in c.execute("SELECT revision,stamp,body FROM qa_decisions ORDER BY revision"):
        if cutoff and datetime.fromisoformat(stamp).timestamp()>=cutoff:
            continue
        e=json.loads(reveal(blob))
        if e["action"]=="undo":
            history.pop()
        else:
            history.append(e)
    for entry in history:
        for key,patch in entry["changes"].items():
            edits.setdefault(key,{}).update(patch)
    return revision,edits,history


def logs():
    path=harness.ROOT/"docs/00_知识索引/知识库.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        return [dict(id=i,title=t,date=d) for i,t,d in db.execute("SELECT id,title,date FROM work_logs ORDER BY date DESC,title")]


def suggestions(info,catalog,edits):
    text=normalize(" ".join([info["title"],info["summary"],*info["topics"]]))
    result=[]
    for row in catalog:
        decision=edits.get("log:"+row["id"],"auto")
        if decision=="hide":
            continue
        words={w for w in jieba.cut_for_search(normalize(row["title"])) if len(w)>=2 and
               w not in {"助手","智能","工程","助手","系统","简报","项目","工作","记忆","智能体","面板","设计","开发","接入"} and re.search(r"\w",w)}
        hits=sorted((w for w in words if w in text),key=lambda w:(-len(w),w))
        hits=[w for j,w in enumerate(hits) if not any(w in x for x in hits[:j])]
        ok=decision=="confirm"
        if ok or len(hits)>=2 or any(len(w)>=3 for w in hits):
            result.append(dict(**row,confirmed=ok,reason="人工确认" if ok else "标题共词 · "+"、".join(hits)))
    return sorted(result,key=lambda r:not r["confirmed"])


def names(values):
    if not isinstance(values,list) or not values or any(not isinstance(x,str) or not x.strip() or len(x.strip())>50 for x in values):
        raise ValueError("请填写有效话题，每个不超过 50 字")
    return list(dict.fromkeys(x.strip() for x in values))


def change(c,protect,reveal,revision,action,item="",topics=None,from_topic="",to_topic="",ids=None,log_id="",state_value=""):
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")
    rev,edits,history=state(c,reveal)
    if rev!=revision:
        raise ValueError("整理记录已有变化，请刷新后重试")
    visible=dict(c.execute("""SELECT t.id,k.body FROM qa_turns t JOIN qa_cards k ON k.id=t.id
        JOIN messages m ON m.id=t.source JOIN sessions s ON m.session=s.id WHERE s.local=1"""))
    changes={}
    if action=="undo":
        if not history:
            raise ValueError("暂无可以撤销的整理")
        targets=history[-1]["changes"]
        if not set(targets)<=visible.keys():
            raise ValueError("关联范围已变化，无法撤销")
        count=len(targets)
    else:
        if action in ("set","log") and item not in visible:
            raise ValueError("轮次不可用")
        if action=="set":
            changes[item]={"topics":names(topics)}
        elif action=="log":
            if log_id not in {r["id"] for r in logs()} or state_value not in ("auto","confirm","hide"):
                raise ValueError("日志或操作无效")
            changes[item]={"log:"+log_id:state_value}
        elif action in ("merge","split"):
            src,dst=names([from_topic,to_topic])
            selected=set(ids or [])
            if action=="split" and (not selected or not selected<=visible.keys()):
                raise ValueError("请选择有效轮次")
            existing=set()
            for i,blob in visible.items():
                tags=edits.get(i,{}).get("topics")
                if tags is None:
                    tags=json.loads(reveal(blob))["topics"]
                existing.update(tags)
                if src in tags and (action=="merge" or i in selected):
                    changes[i]={"topics":names([dst if x==src else x for x in tags])}
            if action=="merge" and dst not in existing:
                raise ValueError("目标话题不存在")
            if action=="split" and set(changes)!=selected:
                raise ValueError("选中的轮次不全属于原话题")
        else:
            raise ValueError("未知整理操作")
        count=len(changes)
        if not count:
            raise ValueError("没有符合条件的轮次")
    data=dict(action=action,changes=changes)
    c.execute("INSERT INTO qa_decisions(stamp,body) VALUES(?,?)",
              (datetime.now(timezone.utc).isoformat(),protect(json.dumps(data,ensure_ascii=False))))
    return dict(revision=rev+1,changed=count)

def refresh_vectors(db,protect,reveal,embed=None):
    """No network or model work inside a database write transaction."""
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=20)) as c:
        batch=c.execute("""SELECT k.id,k.version,k.body FROM qa_cards k JOIN qa_turns t ON k.id=t.id
           JOIN messages m ON t.source=m.id JOIN sessions s ON m.session=s.id
           LEFT JOIN qa_embedding v ON k.id=v.id WHERE s.local=1 AND (v.version IS NULL OR v.version<>k.version)""").fetchall()
    if not batch:return 0
    if embed is None:
        from semantic_local import embed
    texts=[]
    for i,v,blob in batch:
        info=json.loads(reveal(blob))
        texts.append((info["title"]+"。"+info["summary"])[:210])
    vectors=embed(texts)
    if len(vectors)!=len(batch):
        raise ValueError("向量数量不匹配")
    entries=[(i,v,protect(json.dumps([round(x,6) for x in vec]))) for (i,v,_),vec in zip(batch,vectors)]
    with closing(sqlite3.connect(db,timeout=20)) as c,c:
        c.executemany("INSERT OR REPLACE INTO qa_embedding VALUES(?,?,?)",entries)
    return len(entries)


def similar(c,item,visible,reveal):
    rows=dict(c.execute("SELECT v.id,v.body FROM qa_embedding v JOIN qa_cards k ON k.id=v.id AND k.version=v.version"))
    if item not in rows:return {}
    base=json.loads(reveal(rows[item]))
    result={}
    for i,blob in rows.items():
        if i==item or i not in visible:continue
        v=json.loads(reveal(blob))
        score=sum(x*y for x,y in zip(base,v))
        if score>=0.76:
            result[i]=round(score,3)
    return result


def segment_summary(seg,card):
    entries=[card(i) for i in seg["members"]]
    if len(entries)==1:return entries[0]["summary"]
    import jieba.analyse
    terms=jieba.analyse.extract_tags(" ".join(x["summary"] for x in entries),topK=6)
    def representative(entry):
        sentences=[s.strip() for s in re.split(r"(?<=[。！？])| ／ ",entry["summary"]) if s.strip()]
        return max(sentences,key=lambda s:(sum(t in s for t in terms),min(len(s),65)),default=entry["title"])
    parts=["起始 · "+representative(entries[0])]
    if len(entries)>2:
        middle=max(entries[1:-1],key=lambda e:sum(t in e["summary"] for t in terms))
        parts.append("其间 · "+representative(middle))
    parts.append("末轮 · "+representative(entries[-1]))
    return "　".join(parts)
