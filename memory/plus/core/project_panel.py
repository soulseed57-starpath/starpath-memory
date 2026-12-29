"""One project projection for all packaged hosts. No markdown-based routing."""
import re
import association, briefing, history_store, takeover, todos, worklog

def structure(c, project, client):
    reveal=history_store.reveal
    steps,outline=worklog.timeline(c,reveal)
    previous=worklog.previous_days(c,reveal)
    summary=briefing.extract(briefing.read(c,reveal))
    info=takeover.organize(c,project)
    groups=[]
    def card(layer,title,lines,empty='暂无记录'):
        items=[]
        for line in lines:
            text=' '.join(str(line).split())
            if text and not takeover.PRIVATE.search(text) and text not in items:
                items.append(text[:420])
        groups.append(dict(id=layer,title=title,lines=items,empty=empty))
    def entry(x):
        return f"消息 #{x['id']} · {x.get('time',x.get('day',''))} {x['text']}"
    today=[entry(row) for module in outline for h in module['hours'] for row in h['items']]
    recent=[entry(x) for x in previous]
    prior_ids={x['id'] for x in previous}
    recent.extend(entry(x) for x in summary['recent'] if x['day']!='今日' and x['id'] not in prior_ids)
    active=[entry(x) for x in steps]
    stream=[]
    if client=='trae':
        from datetime import datetime,timezone,time
        import trae_stream
        now=datetime.now().date()
        cutoff=datetime.combine(now,time.min).astimezone(timezone.utc).isoformat()
        current=trae_stream.events(c,limit=500)
        previous_events=trae_stream.events(c,limit=30,before=cutoff)
        for event in [x for x in current if x['started']>=cutoff]+previous_events:
            text=trae_stream.label(event)
            stream.append(text)
            if not event['reply']:
                day=datetime.fromisoformat(event['started']).astimezone().date()
                (today if day==now else recent).append(text)
        active=stream[:5]+active
    card('current','我今天干了什么',today,'今天暂无带时间的工作回复')
    card('current','我最近干了什么',recent,'暂无往日工作记录')
    card('current','最近工作动态',active,'暂无带时间的助手动态')
    notes=history_store.project_notes(c,reveal,project)
    tasks=[]
    for task in todos.goals(c,reveal,project):
        i=task['source']
        tasks.append(f"消息 #{i} · {task['text']}")
        tasks.extend(f'↳ #{i} {text}' for parent,text in notes if parent==i)
        tasks.extend(todos.hint_lines(todos.reminders(c,i,reveal)))
    card('current','我的待办',tasks,'暂无已登记待办')
    tools=['memory_home · 项目简报','memory_recall · 按消息编号回查','memory_turns · 对话脉络',
           'memory_associations · 关联问答','memory_append · 待办与备注','memory_search · 按知识编号回查']
    if client=='trae':tools.append('memory_record · 记录工程经验')
    card('current','可用工具',tools)
    card('history','项目知识与资料',[f"知识 #{i} · {kind} · {path}" for i,path,kind,_ in info['rows']])
    card('history','历史对话与关联',association.prepare(c,reveal,project).splitlines()+stream)
    findings=[entry(x) for x in summary['recent'] if re.search('修复|根因|失败|漏掉|异常',x['text'])]
    card('history','经验、教训与纠正',[f'消息 #{i} · {text}' for i,text in notes]+findings+info['lessons'])
    card('history','重要约束与来源',info['constraints']+[entry(x) for x in summary['rules']])
    card('history','待核实的资料',info['pending'],'暂无待核实资料')
    return groups
