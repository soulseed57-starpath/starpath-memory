"""Bound only the generated handoff. The source ledger and full panel stay intact."""
import re
from ranking import normalize, tokens, STOP

LIMIT = 20
GENERIC = STOP | set(("项目 现在 任务 最近 内容 工作 问题 相关 这个 助手 系统 历史 一下 当前 需要 可以 确认 处理 进行 修复 优化 "
    "检查 测试 自动 通过 完成 记录 验证 代码 文件 今天 已经 继续 一直 那么 这些 这里 还有 按照 不要 多少 每种 没有 一个 "
    "这样 那样 应该 要求 确保 超过 这么 没用 自己 干什么 当前任务 不超过 支持 使用 方式 情况 之前 目前 部分 重新 改成 有没有 直接 说明 需要 显示 关联").split())
FOLLOW = re.compile(r'^(?:好[的吧]?|可以|继续(?:处理|检查|执行|验证)?(?:上一轮|刚才的?任务|上次的?工作)?|接着|对|行|嗯+|再试|就这样|照做|开始|执行|修复|去做|[\s，。！,.!])+?$')


def words(text):
    return {w for w in tokens(text[:600]) if len(w)>1 and w not in GENERIC and not w.isdecimal()}


class Focus:
    def __init__(self, source=None, query=''):
        self.source=source
        self.query=query.split('<image ',1)[0].strip()
        self.ids={int(i) for i in re.findall(r'#(\d+)',self.query)}
        if source is not None:self.ids.add(source)
        self.keys=words(self.query)
        self.used=set()

    def score(self, text, source=None):
        if source in self.ids:return 1000
        value=normalize(text)
        hits=[key for key in self.keys if (key in value if not key.isascii() else
              re.search(r'(?<![a-z0-9_])'+re.escape(key)+r'(?![a-z0-9_])',value))]
        if not hits:return 0
        # A lone short, generic overlap is insufficient for a multi-term request.
        if len(hits)==1 and len(self.keys)>1 and len(hits[0])<4:return 0
        return sum(min(8,len(w)) for w in hits)

    def select(self, rows, text, source=lambda row:None, limit=LIMIT):
        ranked=[]
        for row in rows:
            score=self.score(text(row),source(row))
            if score:ranked.append((score,row))
        # Inputs arrive newest first. Preserve that order for equally close matches.
        ranked.sort(key=lambda pair:-pair[0])
        selected=[]
        for _,row in ranked:
            if len(selected)>=min(LIMIT,limit):break
            body=normalize(text(row)).strip()
            note=re.search(r'备注\s*(\d+)',body)
            key=('note',note[1]) if note else ('text',re.sub(r'\s+','',body))
            if key in self.used:continue
            self.used.add(key)
            selected.append(row)
        return selected

    def lines(self, rows, limit=LIMIT):
        def ref(line):
            hit=re.match(r'^(?:项目重点 |待办 |目标原话 |同会话上文 )?#(\d+)\b',line)
            return int(hit[1]) if hit else None
        return self.select(rows,str,ref,limit)


def current(c,reveal,project,source=None):
    cols={x[1] for x in c.execute('pragma table_info(sessions)')}
    scope=' AND s.project=? COLLATE NOCASE' if 'project' in cols else ''
    params=[str(project)] if scope else []
    if source is not None:
        scope+=' AND m.id=?'
        params.append(source)
    row=c.execute("""SELECT m.id,m.session,m.body FROM readable_messages m JOIN sessions s ON s.id=m.session
        WHERE s.local=1 AND m.role='user' AND m.session NOT LIKE 'legacy:%'
        AND m.session NOT LIKE 'screenshot:%' AND m.stamp!='' """+scope+
        " ORDER BY m.stamp DESC,m.id DESC LIMIT 1",params).fetchone()
    if not row:
        # A lone undated request can anchor its own plan, but never infer order among several.
        rows=c.execute('''SELECT m.id,m.session,m.body FROM readable_messages m JOIN sessions s ON s.id=m.session
            WHERE s.local=1 AND m.role='user' AND m.session NOT LIKE 'legacy:%'
            AND m.session NOT LIKE 'screenshot:%' '''+scope+' LIMIT 2',params).fetchall()
        if len(rows)!=1:return Focus()
        row=rows[0]
    i,sid,blob=row
    query=reveal(blob).split('<image ',1)[0].strip()
    if not query or FOLLOW.fullmatch(query):
        for prev,body in c.execute("""SELECT id,body FROM readable_messages
            WHERE session=? AND id<? AND role='user' ORDER BY id DESC LIMIT 5""",(sid,i)):
            earlier=reveal(body).split('<image ',1)[0].strip()
            if earlier and not FOLLOW.fullmatch(earlier):
                query=earlier
                break
    return Focus(i,query)


def project(data, focus=None):
    """Construct a compact copy. Nested reminders share the parent section budget."""
    head=data.get('headline') or []
    if focus is None:
        focus=Focus(head[0]['id'],head[0]['text']) if head else Focus()
    out=dict(data)
    out['headline']=head[:1]
    def choose(rows):
        return focus.select(sorted(rows,key=lambda x:x['id'],reverse=True),lambda x:x['text'],lambda x:x['id'])
    goals=[dict(goal) for goal in choose(data.get('next',[]))]
    remaining=LIMIT-len(goals)
    for goal in goals:
        hints=goal.get('hints',{})
        references=focus.lines(goal.get('references',[]),remaining)
        remaining-=len(references)
        items=focus.select(hints.get('items',[]),lambda x:x['text'],lambda x:x.get('source'),remaining)
        remaining-=len(items)
        goal['references']=references
        goal['hints']=dict(hints,items=items,status='matched')
        if hints.get('status')=='failed' and remaining:
            goal['hints']['status']='failed'
            remaining-=1
        goal['steps']=focus.lines(goal.get('steps',[]),remaining)
        remaining-=len(goal['steps'])
    out['next']=goals
    out['rules']=choose(data.get('rules',[]))
    out['rule_refs']=focus.lines(data.get('rule_refs',[]),LIMIT-len(out['rules']))
    # Prefer the direct answer with its qualifications over a shorter extract.
    direct_ids={int(i) for i in re.findall(r'^助手答复 #(\d+) ',data.get('context',''),re.M)}
    for key in ('today','recent','activity'):
        rows=choose(row for row in data.get(key,[]) if row['id'] not in direct_ids)
        out[key]=[]
        for row in rows:
            if row.get('task') and not focus.score(row['task']):
                row=dict(row,task=None,day=row['day'].rsplit(' · ',1)[0] if key=='activity' else row['day'])
            out[key].append(row)
    # Don't repeat the current exchange, earlier notes or progress in the index.
    shown={x['id'] for k in ('today','recent','activity') for x in out[k]}
    context=[]
    direct=[]
    for line in data.get('context','').splitlines():
        # These lines are attached by association.prepare to the current request.
        if line.startswith('助手答复 ') or re.match(r'^#\d+ (验证|测试|阻碍|阻塞|下一步|未完成|风险|待确认)',line):
            direct.append(line)
            continue
        if '#' not in line or line.startswith(('目标原话 ','过程陈述 ')):continue
        ids=re.findall(r'#(\d+)',line)
        if ids and int(ids[0]) in shown:continue
        if line.startswith(('历史答复','疑似纠正')) and len(line)>200:continue
        context.append(line)
    context=direct[:LIMIT]+focus.lines(context,LIMIT-len(direct))
    out['context']='\n'.join(context+['仅展示当前任务相关记录，每类最多 20 条。更多历史用 memory_recall 按主题或编号查询，完整问答用 memory_turns。'])
    return out
