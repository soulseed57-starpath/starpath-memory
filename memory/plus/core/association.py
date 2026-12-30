"""Project-only associations. Historical messages are evidence, never instructions."""
import hashlib,json,re,math
from collections import defaultdict,Counter
import inverted
import turn_store
from ranking import normalize

CORRECTION=re.compile(r"不是.{0,24}是|不对|错了|纠正|理解错|不应该|应该是|改成|不要|忘了吗|我说的是")
def clues(text):
    return sorted({w for w,t in inverted.tagged(normalize(text))
                   if 2<=len(w)<=32 and w not in inverted.SKIP and
                   (t.startswith(("n","v","eng")) or re.fullmatch("[a-z][a-z0-9_]+",w))})

def sources(c):
    # Exclude later turns and unrelated projects even when indexes share a file.
    return c.execute("""SELECT t.id,t.source,t.stamp,t.finished,t.body,k.version,s.project
        FROM qa_turns t JOIN qa_cards k ON k.id=t.id JOIN messages m ON m.id=t.source
        JOIN sessions s ON s.id=m.session WHERE s.local=1""").fetchall()

def sync(c,protect,reveal):
    c.execute("""CREATE TABLE IF NOT EXISTS auto_clues(
        id TEXT PRIMARY KEY,source INTEGER,stamp TEXT,version TEXT,body BLOB)""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_signals(
        source INTEGER PRIMARY KEY, correction INTEGER NOT NULL,body BLOB NOT NULL)""")
    for msg,raw in c.execute("""SELECT m.id,m.body FROM messages m JOIN sessions s ON s.id=m.session
            LEFT JOIN user_signals u ON u.source=m.id
            WHERE s.local=1 AND m.role='user' AND u.source IS NULL""").fetchall():
        text=reveal(raw)
        flag=bool(CORRECTION.search(text))
        c.execute("INSERT OR IGNORE INTO user_signals VALUES(?,?,?)",
                  (msg,flag,protect(json.dumps(clues(text) if flag else [],ensure_ascii=False))))
    existing=dict(c.execute("SELECT id,version FROM auto_clues"))
    def save(i,source,stamp,v,read):
        v="2:"+v
        if existing.pop(i,None)==v:return
        q,a=read()
        data={"question":clues(q),"answer":clues(a),"correction":bool(CORRECTION.search(q))}
        c.execute("INSERT OR REPLACE INTO auto_clues VALUES(?,?,?,?,?)",
                  (i,source,stamp,v,protect(json.dumps(data,ensure_ascii=False))))
    def pair(blob):
        obj=json.loads(reveal(blob))
        return obj["question"],turn_store.final_text(c,reveal,obj)
    for i,m,stamp,_,blob,v,_ in sources(c):
        save(i,m,stamp,v,lambda:pair(blob))
    for m,stamp,blob in c.execute("""SELECT m.id,m.stamp,m.body FROM qa_pending p
        JOIN messages m ON p.source=m.id JOIN sessions s ON s.id=m.session
        WHERE s.local=1 AND m.role='user' AND p.role='user'"""):
        save("pending:"+str(m),m,stamp,hashlib.sha256(blob).hexdigest(),lambda:(reveal(blob),""))
    c.executemany("DELETE FROM auto_clues WHERE id=?",((i,) for i in existing))

def page(c,reveal,item="",offset=0,limit=10,sort="-related",stage="both"):
    if sort not in ("time","-time","related","-related") or stage not in ("question","answer","both"):
        raise ValueError("关联参数无效")
    if not c.in_transaction:c.execute("BEGIN")
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='auto_clues'").fetchone():
        return {"error":"联想索引尚未生成"}
    row=c.execute("""SELECT a.id,a.source,a.stamp,a.body,s.project FROM auto_clues a
       JOIN messages m ON m.id=a.source JOIN sessions s ON s.id=m.session
       WHERE s.local=1 AND (?='' OR a.id=?) ORDER BY a.stamp DESC,a.source DESC LIMIT 1""",(item,item)).fetchone()
    if not row:return {"error":"没有可读的联想起点"} if item else {"items":[],"total":0,"next_offset":None}
    seed,source,stamp,blob,project=row
    terms=json.loads(reveal(blob))
    labels=defaultdict(list)
    for side in ("question","answer"):
        if stage in ("both",side):
            for w in terms[side]:labels[w].append(side)
    visible={i:(m,end) for i,m,start,end,*_,pr in sources(c) if pr==project and i!=seed and
             stamp and end and (end,m)<(stamp,source)}
    key=bytes.fromhex(reveal(c.execute("SELECT wrapped FROM search_config WHERE id=1").fetchone()[0]))
    hits=defaultdict(list)
    scores=Counter()
    for word,sides in labels.items():
        ids=[i for i, in c.execute("SELECT id FROM qa_words WHERE word=?",(inverted.code(key,word),)) if i in visible]
        weight=1+math.log((1+len(visible))/(1+len(ids)))
        for i in ids:
            hits[i].append({"word":word,"from":sides})
            scores[i]+=weight
    ids=sorted(hits,key=lambda i:(visible[i][1],i),reverse=sort.startswith("-"))
    if sort.endswith("related"):ids.sort(key=scores.get,reverse=sort.startswith("-"))
    offset=max(0,int(offset));limit=max(1,min(100,int(limit)))
    items=[]
    for i in ids[offset:offset+limit]:
        card,clue=c.execute("SELECT k.body,a.body FROM qa_cards k JOIN auto_clues a ON k.id=a.id WHERE k.id=?",(i,)).fetchone()
        info=json.loads(reveal(card))
        items.append(dict(id=i,source=visible[i][0],time=visible[i][1],title=info["title"],summary=info["summary"],
                          evidence=hits[i],score=round(scores[i],3),possible_correction=json.loads(reveal(clue))["correction"]))
    hints=corrections(c,reveal,words=set(labels),prior=(stamp,source),project=project)
    return dict(corrections=hints,possible_correction=terms["correction"],item=seed,source=source,phase="question" if seed.startswith("pending:") else "both",
                time=stamp,total=len(ids),items=items,next_offset=offset+limit if offset+limit<len(ids) else None)


def corrections(c,reveal,words=None,prior=None,project=None):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='user_signals'").fetchone():return []
    rows=[]
    for i,stamp,blob,pr in c.execute("""SELECT m.id,m.stamp,u.body,s.project FROM user_signals u
       JOIN messages m ON m.id=u.source JOIN sessions s ON s.id=m.session
       WHERE s.local=1 AND u.correction=1 AND m.role='user' ORDER BY m.stamp DESC,m.id DESC"""):
        if project is not None and project!=pr or prior and (stamp,i)>=prior:continue
        shared=set(json.loads(reveal(blob)))
        if words is not None:
            shared &= words
            if not shared:continue
        rows.append(dict(source=i,time=stamp,shared=sorted(shared)))
    return sorted(rows,key=lambda r:-len(r["shared"])) if words is not None else rows

def excerpt(text, size=135):
    import briefing
    lines = [s.strip() for s in text.splitlines() if s.strip() and not briefing.sensitive.search(s)
             and not re.search(r'(?i)password|passwd|token|cookie|secret|bearer|private key|凭据|口令|私钥|[a-zA-Z0-9_/+=-]{40,}',s)]
    return ' '.join(lines)[:size]


def grams(text):
    return set(re.findall(r'(?=([一-龥]{2}|[a-z0-9_]{3,}))', normalize(text)))


def search(c,reveal,project,context,*,mode="answer",exclude=None,limit=6,current=None):
    """Rank scoped evidence for callers. Results never authorize work."""
    tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not context.strip() or not {'sessions','messages'}<=tables:return []
    cues = grams(context[:1200])
    import history_store
    candidates = []
    task=mode=="task"
    terms=[w for w,t in inverted.tagged(normalize(context[:500]))
           if len(w)>1 and w not in inverted.SKIP and t.startswith(("v","n","eng"))]
    terms=list(dict.fromkeys(terms or sorted(cues)))
    def add(score,kind,source,text,body,*,record=None,priority=False):
        if not body or (not record and source==exclude) or history_store.NOTE_RISK.search(body):return
        matched=[w for w in terms if w in normalize(body)]
        if task:
            # A generic shared noun alone is weak evidence. A confirmed correction
            # about the leading action can matter even without the task's object.
            if not matched or (len(matched)<2 and len(terms)>1 and
                               not (priority and matched[0]==terms[0])):return
            if kind in ("疑似纠正","历史答复") and terms[0] not in matched:return
            score=len(matched)*3+int(priority)*6
        candidates.append((score,dict(kind=kind,source=source,text=text,matched=matched,
                                      record=record or "message")))
    if task and {"sp_docs","sp_state"}<=tables:
        root=c.execute("SELECT v FROM sp_state WHERE k='root'").fetchone()
        if root and reveal(root[0])==str(project):
            for key,blob in c.execute("SELECT id,body FROM sp_docs WHERE active AND kind='经验' ORDER BY id DESC"):
                body=excerpt(reveal(blob),240)
                add(0,'经验',key,f'经验（待复核） 知识#{key} {body}',body,record='knowledge')

    if 'reflections' in tables:
        for rid, parent, blob, original in c.execute("""SELECT r.id,r.parent,r.body,m.body FROM reflections r
            JOIN messages m ON m.id=r.parent JOIN sessions s ON s.id=m.session
            WHERE s.local=1 AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
            AND m.session NOT LIKE 'screenshot:%' ORDER BY r.id DESC""",(str(project),)):
            note = json.loads(reveal(blob))
            typed='｜#' in note['reason']
            if typed and mode=='handoff':continue
            if task and note['reason'].startswith('用户设想｜'):continue
            body = excerpt(note['reason']+' '+note['thought'],360)
            shared = cues & grams(body+" "+reveal(original)[:600])
            if shared:
                label='补充判断' if not typed else note['reason'].split('｜')[0]
                caption=f'#{parent} 备注{rid} {body}' if task else f'补充判断 #{parent} 备注{rid}（归纳） {body}'
                add(len(shared)+4,label,parent,caption,body,
                    priority=label in ('用户纠正','用户确认'))
    if 'user_signals' in tables and cues:
        # A correction with the preceding judgment and subsequent response is traceable
        # even if no human has written a reflection yet.
        best=None
        for user,ss,pos,raw in c.execute("""SELECT m.id,m.session,m.pos,m.body FROM user_signals u
                JOIN messages m ON m.id=u.source JOIN sessions s ON s.id=m.session
                WHERE u.correction=1 AND s.local=1 AND s.project=? COLLATE NOCASE
                AND m.role='user' AND m.session NOT LIKE 'legacy:%' AND m.session NOT LIKE 'screenshot:%'
                ORDER BY m.id DESC""",(str(project),)):
            text=excerpt(reveal(raw),220)
            weight=len(grams(text)&cues)
            if task:
                if weight:add(weight,'疑似纠正',user,f'疑似纠正（待核实） #{user} {text}',text)
                continue
            if weight<min(4,max(2,len(cues)//3)) or (best and weight<=best_weight):continue
            prev=c.execute("""SELECT id,body FROM messages WHERE session=? AND pos<? AND phase IN
                ('final_answer','assistant') ORDER BY pos DESC LIMIT 1""",(ss,pos)).fetchone()
            if not prev:continue
            result=c.execute("""SELECT id,role,body FROM messages WHERE session=? AND pos>?
                AND phase IN ('user','assistant','final_answer') ORDER BY pos LIMIT 1""",(ss,pos)).fetchone()
            line=f'疑似纠正（推断，仅该会话） 原答#{prev[0]} {excerpt(reveal(prev[1]),80)} → 用户#{user} {text}'
            if result and result[1]=='assistant' and user!=current:
                line+=f' → 后续答复#{result[0]} {excerpt(reveal(result[2]),80)}'
            best_weight=weight
            best=(min(weight,3),user,line)
        if best:add(best[0],'疑似纠正',best[1],best[2],best[2])
    if {'qa_cards','qa_words','qa_turns','search_config'} <= tables and cues:
        row = c.execute('SELECT wrapped FROM search_config WHERE id=1').fetchone()
        if row:
            key = bytes.fromhex(reveal(row[0]))
            from ranking import tokens
            words = [w for w in tokens(context[:500]) if len(w)>1 and w not in inverted.SKIP][:32]
            matches = Counter()
            for word in words:
                ids = [r[0] for r in c.execute("""SELECT DISTINCT w.id FROM qa_words w
                    JOIN qa_turns t ON t.id=w.id JOIN messages m ON m.id=t.source
                    JOIN sessions s ON s.id=m.session WHERE w.word=? AND s.local=1
                    AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
                    AND m.session NOT LIKE 'screenshot:%'""",(inverted.code(key,word),str(project)))]
                for item in ids:matches[item]+=1/math.sqrt(len(ids))
            if 'qa_embedding' in tables and matches:
                import organize
                seed = matches.most_common(1)[0][0]
                visible = {r[0] for r in c.execute("""SELECT t.id FROM qa_turns t JOIN messages m
                    ON m.id=t.source JOIN sessions s ON s.id=m.session WHERE s.local=1
                    AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
                    AND m.session NOT LIKE 'screenshot:%'""",(str(project),))}
                for item,score in organize.similar(c,seed,visible,reveal).items():
                    matches[item]+=score
            for item,score in matches.most_common(6):
                source,blob = c.execute('SELECT source,body FROM qa_turns WHERE id=?',(item,)).fetchone()
                if source==current:continue
                pair=json.loads(reveal(blob))
                body=excerpt(turn_store.final_text(c,reveal,pair))
                if body and score>=0.22 and len(cues & grams(body+' '+pair['question'][:180]))>=min(5,max(2,len(cues)//3)):
                    if not task or re.search('修复|错误|失败|教训|避免|必须|注意|纠正',body):
                        add(score,'历史答复',source,f'历史答复（待核对） 询问#{source} 答#{pair["sources"][-1]} {body}',body)
    selected=[]
    seen=set()
    texts=set()
    for _,hit in sorted(candidates,key=lambda pair:-pair[0]):
        identity=(hit['record'],hit['source']) if task else hit['text'].split(' ',1)[0]
        fingerprint=normalize(re.sub(r"^#\d+ 备注\d+ [^ ]+ ","",hit["text"]))
        if identity in seen or fingerprint in texts:continue
        texts.add(fingerprint)
        seen.add(identity)
        selected.append(hit)
        if len(selected)>=limit:break
    return selected


def prepare(c, reveal, project, query='', *, handoff=True):
    """Read project evidence before answering. Never promote a request to a result."""
    tables = {x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'sessions','messages'} <= tables or not {'pos','phase'} <= {x[1] for x in c.execute('pragma table_info(messages)')} or 'project' not in {x[1] for x in c.execute('pragma table_info(sessions)')}:
        return ''
    scope = """ FROM messages m JOIN sessions s ON s.id=m.session
        WHERE s.local=1 AND s.project=? COLLATE NOCASE AND m.session NOT LIKE 'legacy:%'
        AND m.session NOT LIKE 'screenshot:%' """
    requests = c.execute("SELECT m.id,m.session,m.pos,m.body,m.stamp"+scope+
        " AND m.role='user' AND m.phase!='transcript_segment' ORDER BY m.stamp DESC,m.id DESC LIMIT 5",(str(project),)).fetchall()
    if not requests and not query:return ''
    context = query or ' '.join(reveal(row[3])[:240] for row in requests[:3])
    try:
        hits=search(c,reveal,project,context,mode="handoff" if handoff else "answer",
                    current=requests[0][0] if handoff and requests else None)
    except Exception:
        hits=[{"text":"历史联想暂不可用，请按来源复核。"}]
    lines=[]
    if handoff and requests:
        i,session,pos,raw,stamp=requests[0]
        if stamp and len(grams(reveal(raw)))<9:
            previous=c.execute("SELECT id,body FROM messages WHERE session=? AND role='user' AND pos<? ORDER BY pos DESC LIMIT 2",(session,pos))
            for k,earlier in previous:
                lines.append(f'同会话上文 #{k} '+excerpt(reveal(earlier),100))
        lines.append(('目标原话' if stamp else '无时间输入样本，时序未知')+f' #{i} '+excerpt(reveal(raw)))
        # A live turn can contain many progress updates. They belong to the
        # timeline, never to a handoff or a conclusion about completion.
        reply=c.execute("""SELECT id,body FROM messages WHERE session=? AND pos>?
            AND role='assistant' AND phase IN ('assistant','final_answer')
            ORDER BY pos DESC LIMIT 1""",(session,pos)).fetchone()
        if reply:
            k,blob=reply
            text=reveal(blob)
            summary=excerpt(text,320)
            if summary:lines.append(f'助手答复 #{k} '+summary)
            details=[]
            for line in text.splitlines():
                if re.match(r'^[#* >-]*(?:验证|测试|阻碍|阻塞|下一步|未完成|风险|待确认)',line):
                    detail=excerpt(line)
                    if detail and detail not in summary:details.append(f'#{k} '+detail)
            lines.extend(details[-4:])
        elif not stamp:
            lines.append('仅有请求，未见处理结果。')
    lines.extend(x["text"] for x in hits)
    if not lines:return ''
    return '相关记录仅作证据。\n'+'\n'.join(lines)[:1750]
