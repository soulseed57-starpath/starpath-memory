"""Private, local, Windows account protected conversation history."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import harness
import inverted
import turn_index
import turn_store
import dialogue
from ranking import tokens, coverage


def protect(text):
    import win32crypt
    return win32crypt.CryptProtectData(text.encode(), None, None, None, None, 1)


def reveal(blob):
    import win32crypt
    return win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1].decode()


def visible(event):
    v = event.get("payload", {})
    if event.get("type") != "response_item":
        return None
    role = v.get("role")
    if role == "user":
        text = harness.message(event)
    elif role == "assistant" and v.get("phase") in ("final_answer", "commentary", None):
        text = "\n".join(x.get("text","") for x in v.get("content",[]) if x.get("type")=="output_text")
        text = re.sub(r"^\[(STATUS|COMPLETE)\]\s*", "", text).strip()
    else:
        return None
    if not text or re.search(r"密码|密钥|口令|账号|token\s*[:=]|passw(or)?d|api[_ -]?key|sk-[\w-]{10,}|Bearer\s|PRIVATE KEY|<environment_context>|<INSTRUCTIONS>",text,re.I):
        return None
    return role, text


def archive():
    """Use a separate cursor so the lightweight index can run without the Windows API."""
    with closing(sqlite3.connect(harness.DB,timeout=20)) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,project TEXT,local INTEGER,cursor INTEGER);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, session TEXT,pos INTEGER,
            stamp TEXT, role TEXT, phase TEXT, topics TEXT, body BLOB, UNIQUE(session,pos));
        CREATE INDEX IF NOT EXISTS messages_time ON messages(stamp DESC);
        """)
        note_schema(c)
        inverted.schema(c)
        c.execute("BEGIN IMMEDIATE")
        for name, stop, local in c.execute("SELECT file,cursor,local FROM sources JOIN scope USING(file)").fetchall():
            path = Path(name)
            if not harness.allowed(path):
                continue
            with path.open("rb") as f:
                header = harness.rollout_record(f.readline())
                if not header or header.get("type") != "session_meta" or not header["payload"].get("cwd"):
                    continue
                meta = header["payload"]
                sid = meta.get("id") or path.stem
                row = c.execute("SELECT cursor FROM sessions WHERE id=?", (sid,)).fetchone()
                if row and row[0] == stop:
                    continue
                if row and row[0] < stop:
                    harness.resume_at(f, row[0])
                while f.tell() < stop:
                    pos = f.tell()
                    raw = f.readline()
                    if not raw.endswith(b"\n") or f.tell() > stop:
                        f.seek(pos)
                        break
                    event = harness.rollout_record(raw)
                    if not event:
                        continue
                    pair = visible(event)
                    if pair:
                        role, text = pair
                        stamp = datetime.fromisoformat(event["timestamp"]).astimezone(timezone.utc).isoformat()
                        phase = event["payload"].get("phase") or role
                        c.execute("""INSERT OR IGNORE INTO messages(session,pos,stamp,role,phase,topics,body)
                                     VALUES(?,?,?,?,?,?,?)""",
                                  (sid,pos,stamp,role,phase,"、".join(harness.labels(text)),protect(text)))
                c.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?)",
                          (sid,str(Path(meta["cwd"]).resolve()),local,f.tell()))

        if c.execute("SELECT 1 FROM messages LIMIT 1").fetchone():
            inverted.update(c,protect,reveal)
        turn_store.sync(c,harness.DB,protect,reveal)
        turn_index.sync(c,protect,reveal,excerpt)
        import association
        association.sync(c,protect,reveal)


def excerpt(text, words=(), screenshot=False, budget=150):
    """Choose complete sentences from the record. Never splice different speakers together."""
    lines=[]
    for line in text.splitlines():
        line=" ".join(line.split())
        if screenshot:
            line=re.sub(r"(?<=[\u3400-\u9fff，。！？、：]) +(?=[\u3400-\u9fff，。！？、：])","",line)
            if (re.search(r"内容由.{0,6}生成|发消息或按住|帮我写作|Seedance|KB/S|画面描述（人工智能整理）",line,re.I)
                or line.endswith("》") or line in ("快速","深度思考","复制","分享")
                or not re.search(r"[\u3400-\u9fff]{2}|[a-zA-Z]{4}",line)):
                continue
        if line:
            lines.append(line)
    clean=("".join(lines) if screenshot else " ".join(lines)).strip()
    if not clean:
        clean=text.strip()
    if len(clean)<=budget:
        return clean
    sentences=[p.strip() for p in re.split(r'(?<=[。！？!?；])\s*',clean) if p.strip()]
    def score(p):
        return (sum(w.casefold() in p.casefold() for w in words),
                bool(re.search("因为|所以|为了|决定|如何|需要|解决|希望|意味着|解释|原因|发现|记忆|设计|确认|下一步",p)),
                min(len(p),75),-len(p))
    best=max(range(len(sentences)),key=lambda i:score(sentences[i]))
    core=sentences[best]
    if len(core)>budget:
        clauses=[p.strip() for p in re.split("[，,：:]",core) if p.strip()]
        if clauses:
            core=max(clauses,key=score)
        if len(core)>budget:
            import jieba.analyse
            keys=list(dict.fromkeys([w for w in words if w in core]+jieba.analyse.extract_tags(core,topK=7)))
            return "关键词 · "+"、".join(w for w in keys if len(w)<=24) if any(len(w)<=24 for w in keys) else "长文本，请展开阅读"
        return core
    start=end=best
    while start>0 and len(core)+len(sentences[start-1])<=budget:
        start-=1
        core=sentences[start]+core
    while end+1<len(sentences) and len(core)+len(sentences[end+1])<=budget:
        end+=1
        core+=sentences[end]
    return core


def compress(text, age, query=""):
    limit = 100 if age <= 3 else 50 if age <= 7 else 10 if age >= 30 else 25
    line=excerpt(text,(query,) if query else (),budget=limit)
    if len(line)<=limit:
        return line
    import jieba.analyse
    keys=[]
    for word in [query,*jieba.analyse.extract_tags(text,topK=12)]:
        if word and word in text and word not in keys and len("、".join(keys+[word]))<=limit:
            keys.append(word)
    return "、".join(keys) or "查看完整记录"


def note_schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS reflections(
        id INTEGER PRIMARY KEY, parent INTEGER NOT NULL REFERENCES messages(id),
        written TEXT NOT NULL, body BLOB NOT NULL, token TEXT UNIQUE NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS reflection_parent ON reflections(parent,written)")
    for action in ("UPDATE","DELETE"):
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS no_reflection_{action} BEFORE {action} ON reflections
                      BEGIN SELECT RAISE(ABORT,'append only'); END""")


def append_note(c,item,reason="",thought="",token=None):
    import hashlib
    reason,thought=reason.strip(),thought.strip()
    if reason=="待办":
        import todos
        return todos.register(c,item,thought,token,protect,reveal,getattr(harness,"PROJECT",harness.ROOT))
    if not (reason or thought) or len(reason)>500 or len(thought)>4000:
        raise ValueError("请填写缘由或感悟，缘由限 500 字，感悟限 4000 字")
    if not c.execute("""SELECT 1 FROM messages m JOIN sessions s ON s.id=m.session
                     WHERE m.id=? AND s.local=1 AND m.phase!='commentary'""",(item,)).fetchone():
        raise ValueError("没有可读的记录")
    if NOTE_RISK.search(reason+' '+thought):
        raise ValueError("请去除敏感内容或生成简报文本")
    label=note_label(reason)
    if label:
        if not thought:
            raise ValueError("请填写项目笔记内容")
        kind,refs=label
        for source in set(refs+[item]):
            row=c.execute("""SELECT m.role,m.phase FROM messages m JOIN sessions s ON m.session=s.id
                WHERE m.id=? AND s.local=1 AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
                AND m.session NOT LIKE 'screenshot:%'""",(source,str(getattr(harness,'PROJECT',harness.ROOT)))).fetchone()
            if not row or (source in refs and kind!='助手归纳' and row[0]!='user'):
                raise ValueError("须引用本项目原话，助手推断请标助手归纳")
    note_schema(c)
    token=token or hashlib.sha256(json.dumps([item,reason,thought]).encode()).hexdigest()
    if not c.in_transaction:c.execute("BEGIN IMMEDIATE")
    if not c.execute('SELECT 1 FROM reflections WHERE token=?',(token,)).fetchone():
        for old in notes_for(c,item):
            if old['reason']==reason and old['thought']==thought:return dict(old,parent=item)
    payload=dict(reason=reason,thought=thought)
    c.execute("INSERT OR IGNORE INTO reflections(parent,written,body,token) VALUES(?,?,?,?)",
              (item,datetime.now(timezone.utc).isoformat(),protect(json.dumps(payload,ensure_ascii=False)),token))
    key,parent,stamp,body=c.execute("SELECT id,parent,written,body FROM reflections WHERE token=?",(token,)).fetchone()
    if parent!=item or json.loads(reveal(body))!=payload:
        raise ValueError("请求编号已使用")
    inverted.update(c,protect,reveal)
    return dict(id=key,parent=item,written=stamp,**payload)


def notes_for(c,item,cutoff=None):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='reflections'").fetchone():
        return []
    return [dict(id=k,written=datetime.fromisoformat(t).astimezone().isoformat(),**json.loads(reveal(b)))
            for k,t,b in c.execute("SELECT id,written,body FROM reflections WHERE parent=? ORDER BY written,id",(item,))
            if not cutoff or datetime.fromisoformat(t)<cutoff]


def page(c, query="", item=0, offset=0, limit=6, now=None, all_projects=False, before="", earliest=True, identity="", suggest=0, reader=False, sort='', adjacent=False):
    now = now or datetime.now(timezone.utc)
    offset = max(0,offset)
    cutoff = datetime.fromisoformat(before).astimezone(timezone.utc) if before else None
    scope = """ FROM readable_messages m JOIN sessions s ON m.session=s.id
                WHERE (s.local=1 OR ?) AND phase!='commentary' """
    params=(int(all_projects and not identity),)
    if identity=="图片记忆":
        filters=["m.role='图片记忆'"]
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "memory_images" in tables:
            filters.append("m.id IN (SELECT parent FROM memory_images WHERE written<?)")
            params+=(cutoff.isoformat() if cutoff else "9999",)
        if "screenshot_originals" in tables:
            filters.append("m.id IN (SELECT message_id FROM legacy JOIN screenshot_originals USING(digest))")
        scope+=" AND ("+" OR ".join(filters)+")"
    elif identity:raise ValueError("不支持的分类")
    if item:
        row = c.execute("SELECT body,stamp,role"+scope+" AND m.id=?", (*params,item)).fetchone()
        if not row or (cutoff and (not row[1] or datetime.fromisoformat(row[1])>=cutoff)):
            return {"error":"没有可读的记录"}
        text = reveal(row[0])
        import gallery
        result={"id":item,"text":text[offset:offset+1600],"total":len(text),"next_offset":min(len(text),offset+1600),
                "time":row[1],"role":row[2],"image_count":len(gallery.entries(c,item,cutoff)),
                "notes":notes_for(c,item,cutoff) if not offset else []}
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='legacy'").fetchone():
            meta=c.execute("SELECT metadata FROM legacy WHERE message_id=?",(item,)).fetchone()
            if meta:
                details=json.loads(meta[0])
                result["archive"]={k:details[k] for k in ("kind","time_source","memory_time","category") if k in details}
        if reader and not offset and row[2]=="截图识别" and c.execute(
                "SELECT 1 FROM sqlite_master WHERE name='screenshot_text'").fetchone():
            raw=c.execute("SELECT raw FROM screenshot_text WHERE parent=?",(item,)).fetchone()
            if raw:
                result["dialogue"]=dialogue.get(c,item,reveal)
                result["ocr"]=reveal(raw[0])
        return result
    order="ASC" if earliest and (query.strip() or identity) else "DESC"
    from ranking import fragments, continuous
    runs,words=fragments(query) if adjacent else ((),tokens(query) if query.strip() else ())
    if query.strip() and not words:
        return {"items":[], "terms":[],"total":0,"keywords":[]}
    if not c.execute("SELECT 1 FROM messages LIMIT 1").fetchone():
        return {"items":[], "terms":list(words),"total":0,"keywords":[]}
    if c.in_transaction and c.execute("SELECT 1 FROM search_pending LIMIT 1").fetchone():
        inverted.update(c,protect,reveal)
    limit=max(1,min(limit,100))
    def fetch(start,n,tags):
        return inverted.candidates(c,reveal,scope,params,words,cutoff,order,n,start,tags,sort)
    def sources(row):
        key,_,role,topics,blob,_,_,phase=row
        parts=[reveal(blob)]
        if phase=="legacy":parts.extend([role,topics])
        if role=="截图识别":parts.extend(inverted.brief(c,key,blob,reveal) or ())
        for note in notes_for(c,key,cutoff):parts.extend([note["reason"],note["thought"]])
        return parts
    # Verify long phrases before pagination only for score ordering. Two-character
    # queries already have exact adjacency in postings. Never join separate fields.
    scores={}
    if runs and (len(runs)>1 or len(runs[0])>2) and sort not in ("time","-time"):
        if not c.in_transaction:c.execute("BEGIN")
        rows,total,keywords=fetch(0,256,suggest)
        # Preserve the chosen time tie-break regardless of the number of hits.
        ordered=[]
        for start in range(0,total,256):
            if start:rows,_,_=fetch(start,256,0)
            for row in rows:
                scores[row[0]]=continuous(runs,sources(row))
                ordered.append((row[0],row[1]))
        ordered.sort(key=lambda v:(v[1],v[0]),reverse=order=="DESC")
        ordered.sort(key=lambda v:not v[1])
        ordered.sort(key=lambda v:scores[v[0]][0],reverse=sort!="score")
        rows=[c.execute("SELECT m.id,stamp,role,topics,body,project,session,phase "+scope+" AND m.id=?",(*params,i)).fetchone() for i,_ in ordered[offset:offset+limit]]
    else:
        rows,total,keywords=fetch(offset,limit,suggest)
    results = []
    for key, stamp, role, topics, blob, project, session, phase in rows:
        t = datetime.fromisoformat(stamp) if stamp else None
        if cutoff and (not t or t >= cutoff):
            continue
        text = reveal(blob)
        notes=notes_for(c,key,cutoff)
        source=(role+" "+topics+" "+text) if phase=="legacy" else text
        card=inverted.brief(c,key,blob,reveal) if role=="截图识别" else None
        if card:
            source+=" "+" ".join(card)
        original=coverage(words,source)["matched"]
        trail=[]
        for n in notes:
            extra=n["reason"]+" "+n["thought"]
            terms=coverage(words,extra)["matched"]
            if terms:
                trail.append(dict(id=n["id"],written=n["written"],matched=terms,
                                  snippet=excerpt(extra,terms)))
        hit=set(original).union(*(x["matched"] for x in trail))
        if words and not hit:
            continue
        age = max(0,(now-t).days) if t else 30
        title=""
        if card:
            title,preview=card
        elif role=="截图识别":
            import jieba.analyse
            clean=text.replace("【用户】","").replace("【助手】","")
            tags=[w for w in jieba.analyse.extract_tags(clean,topK=12,allowPOS=("n","vn","nz","eng"))
                  if w not in inverted.SKIP and w!="助手"]
            title="、".join(tags[:3]) or "待整理的截图记忆"
            preview="自动摘句（待整理） · "+excerpt(clean,original,screenshot=True)
        else:
            preview=excerpt(text,original,role=="上传图片识别")
        anchor=max(original,key=len,default="")
        if phase=="legacy" and role in ("历史档案",):
            title=next((v.strip(" #【】") for v in text.splitlines() if v.strip()),"")[:58]
        results.append(dict(id=key,title=title,time=t.astimezone().isoformat(timespec="seconds") if t else "时间待核实",
                            project=Path(project).name,session=session,role=role,topics=topics,
                            summary=preview,brief=title if card else compress(preview,age,anchor),characters=len(text),original=original,note_count=len(notes),
                            note_hits=trail,matched=[w for w in words if w in hit],missing=[w for w in words if w not in hit],
                            percent=round(100*len(hit)/len(words),2) if words else None))
        if runs:
            pct,spans=scores.get(key) or continuous(runs,sources((key,stamp,role,topics,blob,project,session,phase)))
            results[-1].update(percent=pct,continuous=spans)
    if not sort and not runs:
        results.sort(key=lambda r:len(r["matched"]),reverse=True)
    return {"items":results,"terms":list(words),"total":total,"keywords":keywords}


def context(c,ids,budget=12000):
    if not isinstance(ids,list) or any(type(k) is not int or k<=0 for k in ids):
        raise ValueError("记忆编号必须为正整数")
    if type(budget) is not int or budget < 1:
        raise ValueError("字数上限必须为正整数")
    keys=list(dict.fromkeys(ids))
    if not 1<=len(keys)<=10:
        raise ValueError("选择 1 至 10 条记忆")
    if budget < len(keys):
        raise ValueError("每条至少保留一个字符")
    parts=[]
    for k in keys:
        row=page(c,item=k)
        if "error" in row:
            raise ValueError("没有可读的记录")
        body=reveal(c.execute("SELECT body FROM readable_messages WHERE id=?",(k,)).fetchone()[0])
        text=f"【历史资料 #{k} · {row['time'] or '时间待核实'}】\n"+body
        for n in row["notes"]:
            text+=f"\n【续写 {n['written']}】\n{n['reason']}\n{n['thought']}"
        size=budget//len(keys)
        marker="…（有截断，可按编号展开）"[:size]
        parts.append(text if len(text)<=size else text[:size-len(marker)]+marker)
    return {"items":parts,"ids":keys}


NOTE_GUIDE = (
    '对用户已交办或认可的任务，写计划用 memory_append(item=用户需求编号, reason="待办", thought="准备做的事", token="唯一标识")，先看返回的历史提醒。失败可原样重试，提醒不授权、不派单。'

    '用户强调重点，或发现值得复用的决定、纠正、经验、方向时，主动记笔记，无须等用户说“记下来”。'
    '先用 memory_recall(query="主题") 找原话，再用 memory_recall(item=编号) 核对原文和 notes。'
    '优先挂已有待办的原消息，否则挂来源消息。调用 memory_append(item=编号, reason="用户设想｜#来源编号", '
    'thought="新增要点与范围", token="本次唯一标识")。缘由可换为用户确认、用户纠正或助手归纳。仅用户明确确认的长期规则可作为重要约束依据，保留适用范围。'
    '标注后自动列入项目重点，挂在待办原消息下也会显示在该任务的参考里。下一步另用“助手归纳｜#来源编号”写明待讨论或待验证项。同编号回读 notes 确认，重试沿用 token。'
    '先确认本宿主已提供上述工具，缺失时只说明未写入。只记增量，勿摘抄简报、私密信息或不许记录的内容。设想与归纳不授权、不派单、不作为完成证据。'
)
NOTE_TYPES = ('用户设想','用户确认','用户纠正','助手归纳')
NOTE_RISK = re.compile(r'(?i)密码|密钥|私钥|口令|凭据|账号|密码|令牌|secret|bearer|token\s*[:=]|password|api[_ -]?key|cookie|https?://|[\w.-]+@[\w.-]+|\d{10}|[a-z0-9+/=_-]{48,}|自动记忆简报|starpath:managed|memory_append\s*\(|<instructions>|\[项目笔记\]')


def note_label(reason):
    label,sep,refs=reason.partition('｜')
    if not sep or label not in NOTE_TYPES:return None
    if not re.fullmatch(r'#\d+(?:[、,， ]+#\d+){0,7}',refs):
        raise ValueError('项目笔记须注明原话编号，例如 #123、#124')
    return label,[int(i) for i in re.findall(r'\d+',refs)]


def project_notes(c,decode,project):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='reflections'").fetchone():return []
    rows=c.execute("""SELECT r.id,r.parent,r.body FROM reflections r
        JOIN messages m ON m.id=r.parent JOIN sessions s ON s.id=m.session
        WHERE s.local=1 AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
        AND m.session NOT LIKE 'screenshot:%' ORDER BY r.id DESC""",(str(project),))
    result=[]
    for rid,parent,blob in rows:
        data=json.loads(decode(blob))
        try:label=note_label(data['reason'])
        except ValueError:continue
        if not label or NOTE_RISK.search(data['thought']):continue
        text=' '.join(data['thought'].split())[:180]
        result.append((parent,f"备注{rid} · {data['reason']} · {text}"))
    return result
