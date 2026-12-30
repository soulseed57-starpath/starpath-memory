"""Project-scoped conversation navigation. Links are computed from visible turns only."""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
import jieba
import harness
import inverted
import organize
import turn_store
from ranking import tokens, normalize

ALIASES={
    "页面访问":r"打不开|进不去|打开文件|离线入口|在线页|阅读入口|看不进去",
    "图片识别":r"长截图|图片转|图片识别|文字识别|ocr|识别文字|重新识别|分段重叠",
    "记忆关系":r"一问一答|离散|链表|网状|话题|关联记忆",
    "分页浏览":r"翻页|分页|页码|末页|最后一页|跳页",
    "智能体架构":r"harness|智能体架构|工具调用",
}
VERSION="v2"


def topic_names(q,a):
    matches=[k for k,p in ALIASES.items() if re.search(p,q,re.I)]
    labels=harness.labels(q)
    if not matches and not labels:
        matches=[k for k,p in ALIASES.items() if re.search(p,a,re.I)]
    return list(dict.fromkeys(matches+labels))


def sync(c,protect,reveal,excerpt):
    organize.schema(c)
    c.execute("CREATE TABLE IF NOT EXISTS qa_cards(id TEXT PRIMARY KEY,version TEXT,body BLOB)")
    c.execute("CREATE TABLE IF NOT EXISTS qa_words(word BLOB,id TEXT,PRIMARY KEY(word,id)) WITHOUT ROWID")
    c.execute("CREATE INDEX IF NOT EXISTS qa_inverse ON qa_words(id)")
    c.execute("CREATE TABLE IF NOT EXISTS qa_topics(topic BLOB,id TEXT,PRIMARY KEY(topic,id)) WITHOUT ROWID")
    c.execute("CREATE INDEX IF NOT EXISTS qa_topic_inverse ON qa_topics(id)")
    for table in ("qa_cards","qa_words","qa_topics"):
        c.execute(f"DELETE FROM {table} WHERE id NOT IN (SELECT id FROM qa_turns)")
    if not c.execute("SELECT 1 FROM qa_turns LIMIT 1").fetchone():
        return
    key=bytes.fromhex(reveal(c.execute("SELECT wrapped FROM search_config WHERE id=1").fetchone()[0]))
    for i,blob,source,session,old,brief in c.execute("""SELECT t.id,t.body,t.source,t.session,k.version,b.body
        FROM qa_turns t LEFT JOIN qa_cards k ON k.id=t.id LEFT JOIN memory_briefs b ON b.parent=t.source""").fetchall():
        version=VERSION+hashlib.sha256(blob+(brief or b"")).hexdigest()
        if version==old:
            continue
        data=json.loads(reveal(blob))
        q,a=data["question"],turn_store.final_text(c,reveal,data)
        card=None
        if brief and session.startswith("screenshot:"):
            row=c.execute("SELECT body FROM readable_messages WHERE id=?",(source,)).fetchone()
            card=inverted.brief(c,source,row[0],reveal)
        names=topic_names(q,a)
        nouns=Counter(w for w,t in inverted.tagged(normalize(q)) if t.startswith("n") and 2<=len(w)<=12 and w not in inverted.SKIP)
        if not names:
            names=[w for w,_ in nouns.most_common(2)]
        title,summary=card or (" · ".join(names[:2]) or "对话摘录",excerpt(q,budget=80)+" ／ "+excerpt(a,budget=100))
        if not card and nouns:
            title=" · ".join(dict.fromkeys([title]+[w for w,_ in nouns.most_common(2)]))
        info=dict(title=title,summary=summary,topics=names)
        c.execute("INSERT OR REPLACE INTO qa_cards VALUES(?,?,?)",(i,version,protect(json.dumps(info,ensure_ascii=False))))
        text=normalize(" ".join([q,data["answer"],title,summary,*names]))
        words=set(jieba.cut_for_search(text))|set(re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]",text))
        words.update(re.findall(r"(?=([\u3400-\u9fff]{2}))",text))
        for table,values in (("qa_words",words),("qa_topics",names)):
            c.execute(f"DELETE FROM {table} WHERE id=?",(i,))
            c.executemany(f"INSERT INTO {table} VALUES(?,?)",((inverted.code(key,w),i) for w in values if w.strip()))


def page(c,reveal,query="",day="",topic="",sort="time",offset=0,limit=20,focus="",item="",snapshot="",before="",adjacent=False):
    if not c.in_transaction:
        c.execute("BEGIN")
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='qa_cards'").fetchone():
        raise ValueError("问答索引尚未就绪")
    from ranking import fragments,continuous
    runs,words=fragments(query) if adjacent else ((),tokens(query[:256]) if query.strip() else ())
    fields=sort.split(",")
    if any(f not in ("time","-time","score","-score","related","-related") for f in fields):
        raise ValueError("不支持的排序")
    limit=min(100,max(1,int(limit)))
    offset=max(0,int(offset))
    cutoff=datetime.fromisoformat(before).timestamp() if before else None
    revision,edits,_=organize.state(c,reveal,cutoff)
    meta={}
    digest=hashlib.sha256()
    for i,s,n,stamp,end,src,version in c.execute("""SELECT t.id,t.session,t.seq,t.stamp,t.finished,t.source,k.version
        FROM qa_turns t JOIN qa_cards k ON k.id=t.id JOIN messages m ON m.id=t.source
        JOIN sessions s ON m.session=s.id WHERE s.local=1 ORDER BY t.session,t.seq"""):
        if cutoff and (not end or datetime.fromisoformat(end).timestamp()>=cutoff):
            continue
        local=datetime.fromisoformat(stamp).astimezone().isoformat(timespec="seconds") if stamp else ""
        meta[i]=(s,n,local,src)
        digest.update(str((i,version,s,n,local)).encode())
    digest.update(str((revision,query,day,topic,sort,focus,before,adjacent)).encode())
    sig=digest.hexdigest()
    if snapshot and snapshot!=sig:
        return dict(error="索引或查询已变化，请重新开始分页",restart=True)
    if (item and item not in meta) or (focus and focus not in meta):
        return dict(error="找不到可见轮次")
    cache={}
    def card(i):
        if i not in cache:
            cache[i]=json.loads(reveal(c.execute("SELECT body FROM qa_cards WHERE id=?",(i,)).fetchone()[0]))
            patch=edits.get(i,{})
            cache[i]["manual"]="topics" in patch
            if "topics" in patch:
                cache[i]["topics"]=patch["topics"]
        return cache[i]
    topics=defaultdict(set)
    names={}
    for t,i in c.execute("SELECT topic,id FROM qa_topics"):
        if i in meta:
            topics[i].add(t)
    if meta:
        key=bytes.fromhex(reveal(c.execute("SELECT wrapped FROM search_config WHERE id=1").fetchone()[0]))
        for i in meta:
            if "topics" in edits.get(i,{}):
                topics[i]={inverted.code(key,t) for t in card(i)["topics"]}
            if topics[i]-names.keys():
                for name in card(i)["topics"]:
                    names[inverted.code(key,name)]=name
    if item:
        body=json.loads(reveal(c.execute("SELECT body FROM qa_turns WHERE id=?",(item,)).fetchone()[0]))
        catalog=[] if cutoff else organize.logs()
        logs=organize.suggestions(card(item),catalog,edits.get(item,{}))
        semantic=organize.similar(c,item,meta,reveal)
        links=[]
        s,n,when,_=meta[item]
        for i,(other,num,date,_) in meta.items():
            if i==item:continue
            kinds=[]
            if s==other and abs(n-num)==1:
                kinds.append("上一轮" if num<n else "下一轮")
            shared=topics[i]&topics[item]
            if shared:
                kinds.append("共同话题 · "+"、".join(sorted(names[t] for t in shared)))
            if i in semantic:
                kinds.append("语义相似（推测） "+str(semantic[i]))
            if kinds:
                links.append(dict(id=i,title=card(i)["title"],kind=" / ".join(kinds),time=date))
        links.sort(key=lambda l:("一轮" not in l["kind"],l["time"],l["id"]))
        return dict(**card(item),id=item,time=when,question=body["question"],answer=body["answer"],sources=body["sources"],links=links,logs=logs,catalog=catalog,revision=revision)
    score=Counter()
    if words and meta:
        for word in words:
            score.update(i for i, in c.execute("SELECT id FROM qa_words WHERE word=?",(inverted.code(key,word),)) if i in meta)
        for i,change in edits.items():
            if i in meta and "topics" in change:
                match=" ".join(normalize(t) for t in change["topics"])
                score[i]=max(score[i],sum(w in match for w in words))
        if runs:
            for i in list(score):
                if not score[i]:continue
                body=json.loads(reveal(c.execute("SELECT body FROM qa_turns WHERE id=?",(i,)).fetchone()[0]))
                info=card(i)
                score[i]=continuous(runs,[body["question"],body["answer"],info["title"],info["summary"],*info["topics"]])[0]
        for label,pattern in (() if runs else ALIASES.items()):
            if re.search(pattern,query,re.I):
                code=inverted.code(key,label)
                for i in meta:
                    if code in topics[i] and not score[i]:score[i]=0.01
    base=[i for i in meta if not query.strip() or score[i]]
    tag=inverted.code(key,topic) if topic and meta else None
    def dayof(i):return meta[i][2][:10] or "未定"
    days=Counter(dayof(i) for i in base if not topic or tag in topics[i])
    in_day=[i for i in base if not day or dayof(i)==day]
    counts=Counter(names[t] for i in in_day for t in topics[i])
    ids=[i for i in in_day if not topic or tag in topics[i]]
    related={i:len(topics[i]&topics[focus]) if focus else sum(counts[names[t]]-1 for t in topics[i]) for i in ids}
    keys={"time":lambda i:meta[i][2],"score":score.__getitem__,"related":related.__getitem__}
    ids.sort(key=lambda i:(meta[i][0],meta[i][1],i))
    for field in reversed(fields):
        ids.sort(key=keys[field.lstrip("-")],reverse=field.startswith("-"))
    if any(x.endswith("time") for x in fields):
        ids.sort(key=lambda i:not meta[i][2])
    items=[dict(id=i,time=meta[i][2],source=meta[i][3],**card(i),percent=score[i] if runs else round(100*int(score[i])/len(words),2) if words else None,related=related[i]) for i in ids[offset:offset+limit]]
    segments=[]
    if day or topic:
        last={}
        for i in sorted(ids,key=lambda i:meta[i][:2]):
            s,n,*_=meta[i]
            for label in ([topic] if topic else card(i)["topics"] or ["待归类"]):
                prior=last.get((s,label))
                if prior and prior[0]==n-1:
                    seg=prior[1]
                    seg["last"]=i
                    seg["count"]+=1
                    seg["members"].append(i)
                else:
                    seg=dict(topic=label,first=i,last=i,count=1,members=[i])
                    segments.append(seg)
                last[s,label]=(n,seg)
        for segment in segments:
            segment["summary"]=organize.segment_summary(segment,card)
        segments.sort(key=lambda r:meta[r["first"]][2] or "9999")
    return dict(revision=revision,total=len(ids),items=items,terms=words,snapshot=sig,
                next_offset=offset+limit if offset+limit<len(ids) else None,
                topics=[dict(name=t,count=n) for t,n in sorted(counts.items(),key=lambda p:(-p[1],p[0]))],
                days=[dict(day=d,count=n) for d,n in sorted(days.items(),reverse=True)],segments=segments)

def collect(c,reveal,**filters):
    """Read the whole ordered manifest inside one database snapshot, without injecting every body."""
    filters.pop("offset",None)
    result=page(c,reveal,**filters)
    if "error" in result:
        return result
    ids=[row["id"] for row in result.pop("items")]
    cursor=result["next_offset"]
    filters["snapshot"]=result["snapshot"]
    while cursor is not None:
        part=page(c,reveal,offset=cursor,**filters)
        if "error" in part or not part["items"]:
            return dict(error="清单读取中断，请重试",restart=True)
        ids.extend(row["id"] for row in part["items"])
        cursor=part["next_offset"]
    if len(ids)!=result["total"] or len(set(ids))!=len(ids):
        return dict(error="清单条数不一致，请重试",restart=True)
    return dict(total=len(ids),ids=ids,terms=result["terms"],snapshot=result["snapshot"],next_offset=None)
