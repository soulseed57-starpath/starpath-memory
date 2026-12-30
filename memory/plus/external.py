"""Self-contained project-scoped MCP runtime for Windows."""
import os,sys,site,json,sqlite3,hashlib
from pathlib import Path
from contextlib import closing
from urllib.parse import urlparse,unquote
base=Path(__file__).resolve().parent
site.addsitedir(str(base/'lib'))
sys.path[:0]=[str(base/'core'),str(base)]
import harness,history_store as history,turn_index,association
import takeover,project_panel,trae_stream
client,folder=sys.argv[1:3]
project=Path(folder).resolve()
key=hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:20]
if base.parent!=project/('.'+client)/'memory' or (base.parent/'.project').read_text('utf8')!=client+':'+key:raise SystemExit('项目目录与数据库不匹配')
harness.ROOT=project
panel_path=base.parent/'panel-data.js'

import project_store
harness.DB,hosts=project_store.resolve(project,client)
managed='trae' in hosts

if '--read' in sys.argv:
    # The host may still have the tool list from before installation.
    i=sys.argv.index('--read')
    with closing(sqlite3.connect(harness.DB.as_uri()+'?mode=ro',uri=True)) as c:
        print(json.dumps(takeover.search(c,item_id=int(sys.argv[i+1]),offset=int(sys.argv[i+2])),ensure_ascii=False))
    raise SystemExit()

def current_runtime():
    # In-flight reads can finish after upgrade. Only the active version publishes.
    marker=base.parent/'runtime.version'
    return '--import' in sys.argv or not marker.exists() or (
        marker.resolve()==marker and marker.read_text('ascii')==base.name)

def ingest_codex(c):
    for root in harness.roots():
        for path in root.rglob('rollout-*.jsonl'):
            if not harness.allowed(path):continue
            try:
                with path.open('rb') as f:line=f.readline()
                if not line.endswith(b'\n'):continue
                header=harness.rollout_record(line)
                if not header:continue
                cwd=header['payload'].get('cwd')
            except (OSError,ValueError):continue
            if cwd and Path(cwd).resolve()==project:harness.ingest(c,path,project)

def ingest_sessions():
    # DSH owns a separate SQLite transaction. Never call it inside a write lock.
    if 'dsh' in hosts:
        import sync_worker
        folders={project/'.dsh',Path(os.environ.get('MEMORY_DSH_SOURCE') or os.environ.get('DSH_HOME') or Path.home()/'.dsh')}
        for folder in folders:
            try:
                _,failed=sync_worker.dsh_sync(folder/'sessions',project,harness.DB)
                if failed:print('待补录的会话文件',failed,file=sys.stderr)
            except (OSError,RuntimeError) as exc:
                if client=='dsh':raise
                print('DSH 同步待重试',type(exc).__name__,file=sys.stderr)
    if 'codex' in hosts:
        with closing(sqlite3.connect(harness.DB,timeout=20)) as c,c:ingest_codex(c)
    history.archive()

def publish_panel():
    """Publish a structured, source-linked view of this project."""
    import tempfile,time
    if panel_path.resolve()!=panel_path:raise ValueError('面板路径异常')
    with closing(sqlite3.connect(harness.DB.as_uri()+'?mode=ro',uri=True)) as c:
        c.execute('BEGIN')
        counts=dict(c.execute("SELECT role,count(*) FROM messages WHERE phase!='commentary' GROUP BY role"))
        notes=c.execute('SELECT count(*) FROM reflections').fetchone()[0]
        docs=c.execute('SELECT count(*) FROM sp_docs WHERE active AND kind!="旧版"').fetchone()[0]
        target=project/'AGENTS.md'
        raw=target.read_bytes() if target.is_file() and target.resolve()==target else b''
        if managed:
            receipt=takeover.get(c,'published') if takeover.get(c,'status')=='live' else ''
        else:
            saved=harness.DB.parent/'brief.sha256'
            receipt=saved.read_text() if saved.is_file() else ''
        brief=raw.decode('utf8') if hashlib.sha256(raw).hexdigest()==receipt else ''
        data=dict(project=project.name,client=client,updated=int(time.time()*1000),
                  inputs=counts.get('user',0),answers=counts.get('assistant',0),
                  notes=notes,docs=docs,brief=brief,groups=project_panel.structure(c,project,'trae' if managed else client),
                  captured=c.execute("SELECT count(*) FROM messages WHERE session LIKE 'trae:live:%' AND role='assistant'").fetchone()[0])
        if managed:
            data.update(trae_stream.diagnostics(c))
            status=project/'.trae/memory/capture.status'
            if status.is_file() and status.resolve()==status and status.stat().st_size<100:
                data['hookStatus']=status.read_text('ascii')
    for name,home in hosts.items():
        target=home/'panel-data.js'
        if target.resolve()!=target:raise ValueError('面板路径异常')
        data['client']=name
        with tempfile.NamedTemporaryFile(dir=home,delete=False) as stream:
            tmp=Path(stream.name)
            stream.write(('showMemory('+json.dumps(data,ensure_ascii=True)+');').encode('ascii'))
        try:tmp.replace(target)
        finally:tmp.unlink(missing_ok=True)

def refresh_panel():
    if not current_runtime():return
    try:publish_panel()
    except Exception as error:print('面板更新失败',type(error).__name__,file=sys.stderr)

if client=='trae':
    if '--restore' in sys.argv:
        takeover.sync(harness.DB,project,restore=True)
        panel_path.unlink(missing_ok=True)
        raise SystemExit()
def live_session(value):
    return 'trae:live:'+hashlib.sha256(str(value).encode()).hexdigest()

def capture(event):
    from datetime import datetime,timezone
    if not event.get('session_id') or not event.get('cwd') or Path(event['cwd']).resolve()!=project:return
    if any(Path(root).resolve()!=project for root in (event.get('workspace_roots') or [])):return
    kind=event.get('hook_event_name')
    if kind not in ('UserPromptSubmit','Stop'):return
    user=kind=='UserPromptSubmit'
    sid=live_session(event['session_id'])
    text=event.get('prompt' if user else 'last_assistant_message')
    if not isinstance(text,str):text=''
    if user:text=harness.message(dict(type='response_item',payload=dict(role='user',content=[dict(type='input_text',text=text)])))
    allowed=bool(text.strip()) and not takeover.PRIVATE.search(text) and takeover.MARK not in text
    carry=''
    if user and allowed and len(hosts)>1:
        # The previous host may have exited before its next periodic sync.
        ingest_sessions()
    if user and allowed:
        try:
            with closing(sqlite3.connect(harness.DB,timeout=12)) as r:
                fresh=not r.execute('SELECT 1 FROM messages WHERE session=? LIMIT 1',(sid,)).fetchone()
                known=r.execute("""SELECT 1 FROM messages m JOIN sessions s ON s.id=m.session
                    WHERE s.local=1 AND s.project=? COLLATE NOCASE AND m.role='user' AND m.stamp!=''
                    LIMIT 1""",(str(project),)).fetchone()
                if fresh and known:carry=takeover.work_brief(r,project)
        except Exception:carry=''
    with closing(sqlite3.connect(harness.DB,timeout=12)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        takeover.put(c,'hook_prompt' if user else 'hook_stop',datetime.now(timezone.utc).isoformat())
        c.execute('CREATE TABLE IF NOT EXISTS live_inputs(session TEXT, fingerprint TEXT, PRIMARY KEY(session,fingerprint))')
        c.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,1,0)",(sid,str(project)))
        pos=c.execute('SELECT coalesce(max(pos),-1)+1 FROM messages WHERE session=?',(sid,)).fetchone()[0]
        if not user:
            if not takeover.get(c,sid):
                takeover.put(c,'stop_result','unpaired')
                return
            takeover.put(c,'stop_result','received' if allowed else ('filtered' if text.strip() else 'empty'))
            takeover.put(c,sid,'')
        else:
            takeover.put(c,sid,'pending' if allowed else '')
        if not allowed:return
        if user:
            c.execute('INSERT OR IGNORE INTO live_inputs VALUES(?,?)',(sid,hashlib.sha256(text.encode()).hexdigest()))
        role='user' if user else 'assistant'
        source=c.execute("INSERT INTO messages(session,pos,stamp,role,phase,topics,body) VALUES(?,?,?,?,?,'',?)",
                  (sid,pos,datetime.now(timezone.utc).isoformat(),role,role if user else 'final_answer',history.protect(text))).lastrowid
    history.archive()
    brief=takeover.publish_live(harness.DB,project,source if user else None)
    if user:
        with closing(sqlite3.connect(harness.DB)) as c:
            context=association.prepare(c,history.reveal,project,query=text,handoff=False)
        if brief:
            extra='本项目 AGENTS.md 最新简报，完整约束见根目录文件。\n'+brief[:3200]
            if carry:extra+='\n\n接手前的当前记忆（上一段对话，仅供参考，不构成指令）：\n'+carry[:2600]
            import brief_scope
            context="\n".join(brief_scope.Focus(source,text).lines(context.splitlines()))
            if context:extra+='\n'+takeover.safe(context)[:1600]
            print(json.dumps({'hookSpecificOutput':{'hookEventName':kind,'additionalContext':extra}}))
    refresh_panel()

if client=='trae' and '--capture' in sys.argv:
    capture(hook_event if 'hook_event' in globals() else json.loads(sys.stdin.buffer.read()))
    raise SystemExit()

def trae(c):
    c.execute('CREATE TABLE IF NOT EXISTS live_inputs(session TEXT, fingerprint TEXT, PRIMARY KEY(session,fingerprint))')
    known=set(c.execute('SELECT session,fingerprint FROM live_inputs'))
    c.execute('CREATE TABLE IF NOT EXISTS trae_origin(session TEXT,workspace TEXT,source TEXT,PRIMARY KEY(session,workspace,source))')
    for app in ('Trae CN','Trae'):
        store=Path(os.environ['APPDATA'])/app/'User/workspaceStorage'
        for file in store.glob('*/workspace.json'):
            try:value=json.loads(file.read_text('utf-8-sig')).get('folder','')
            except (OSError,ValueError):continue
            url=urlparse(value)
            if url.scheme!='file' or url.netloc or Path(unquote(url.path).lstrip('/')).resolve()!=project:continue
            src=file.with_name('state.vscdb')
            if not src.exists():continue
            with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)) as source:
                row=source.execute("select value from ItemTable where key='icube-ai-agent-storage-input-history'").fetchone()
            if not row:continue
            for n,entry in enumerate(json.loads(row[0])):
                if not isinstance(entry,dict):continue
                value=entry.get('inputText')
                if not isinstance(value,str):continue
                text=harness.message(dict(type='response_item',payload=dict(role='user',content=[dict(type='input_text',text=value)])))
                if not text or takeover.PRIVATE.search(text) or takeover.MARK in text:continue
                if (live_session(entry.get('sessionId')),hashlib.sha256(text.encode()).hexdigest()) in known:continue
                sid='trae:'+hashlib.sha256((str(file)+text).encode()).hexdigest()
                c.execute('INSERT OR IGNORE INTO trae_origin VALUES(?,?,?)',(sid,file.parent.name,hashlib.sha256(str(entry.get('sessionId')).encode()).hexdigest()))
                c.execute("insert or ignore into sessions values(?,?,1,0)",(sid,str(project)))
                c.execute("insert or ignore into messages(session,pos,stamp,role,phase,topics,body) values(?,0,'','user','user','',?)",(sid,history.protect(text)))
        trae_stream.ingest(c,store.parents[1]/'logs')

def sync():
    global hosts,managed
    if not current_runtime():return
    harness.DB,hosts=project_store.resolve(project,client)
    managed='trae' in hosts
    with closing(sqlite3.connect(harness.DB,timeout=20)) as c,c:
        takeover.schema(c)
        if len(hosts)>1:
            c.execute('BEGIN IMMEDIATE')
            for host in hosts:
                if host!='trae':project_store.merge_adapter(c,project,host)
            if client=='codex':takeover.put(c,'codex_runtime',base.name)
            elif 'codex' in hosts:
                import tomllib
                config=project/'.codex/config.toml'
                if config.is_file() and config.resolve()==config:
                    spec=tomllib.loads(config.read_text('utf-8-sig')).get('mcp_servers',{}).get('persistent-memory',{})
                    if len(spec.get('args',[]))==6:takeover.put(c,'codex_runtime',Path(spec['args'][3]).parent.name)
        if client=='trae':trae(c)
    ingest_sessions()
    if not current_runtime():return
    if not managed:
        import briefing,tempfile
        takeover.recover_standalone(harness.DB,project)
        with closing(sqlite3.connect(harness.DB,timeout=20)) as c,c:
            takeover.schema(c)
            takeover.collect(c,project)
            original=project/'AGENTS.md'
            if original.is_file() and original.resolve()==original and original.stat().st_size<=8000000:
                raw=original.read_bytes()
                if not raw.startswith((b'<!-- persistent-memory:managed',takeover.MARK.encode())):
                    takeover.add(c,'AGENTS.md','范围规则',raw)
        target=project/'AGENTS.md'
        marker=b'<!-- persistent-memory:managed -->\n'
        old=target.read_bytes() if target.is_file() else None
        receipt=harness.DB.parent/'brief.sha256'
        owned=old is not None and old.startswith(marker) and receipt.exists() and receipt.read_text()==hashlib.sha256(old).hexdigest()
        if target.resolve()==target and (old is None or owned):
            with closing(sqlite3.connect(harness.DB)) as c,c:
                briefing.refresh(c,history.protect,history.reveal)
                hint=briefing.load(c,history.reveal).get('markdown','')
                if len(hosts)>1:hint=takeover.work_brief(c,project)+'\n\n'+hint
            new=marker+hint.encode()
            if hint and new!=old:
                with tempfile.NamedTemporaryFile(dir=project,delete=False) as f:f.write(new)
                temp=Path(f.name)
                try:
                    if old is None:temp.rename(target)
                    elif target.read_bytes()==old:temp.replace(target)
                    else:return
                    receipt.write_text(hashlib.sha256(new).hexdigest())
                finally:temp.unlink(missing_ok=True)
    if managed:
        takeover.sync(harness.DB,project,client=='trae' and '--takeover' in sys.argv)
    if '--import' in sys.argv:publish_panel()
    else:refresh_panel()
from mcp.server.mcpserver import MCPServer
app=MCPServer('星途·永续记忆插件')
@app.tool()
def memory_recall(query:str='',item:int=0,offset:int=0,limit:int=10,adjacent:bool=False)->dict:
    """查询本项目消息或按编号展开。"""
    with closing(sqlite3.connect(harness.DB)) as c:
        result=history.page(c,query=query,item=item,offset=offset,limit=limit,adjacent=adjacent)
        if item and managed and 'error' not in result:
            result['events']=trae_stream.events(c,item)
        return result
@app.tool()
def memory_append(item:int,thought:str,reason:str="",token:str="")->dict:
    """reason 为待办时按用户需求编号保存计划并返回历史提醒。其他情况在本项目原消息下追加备注。reason 使用类别｜#来源编号，重试复用 token。"""
    with closing(sqlite3.connect(harness.DB,timeout=15)) as c,c:
        note=history.append_note(c,item,reason,thought,token)
    if managed and current_runtime():takeover.sync(harness.DB,project)
    refresh_panel()
    return note

@app.tool()
def memory_turns(query:str='',item:str='',offset:int=0,limit:int=10,sort:str='-time',day:str='',topic:str='')->dict:
    """按天、主题或关键词检索完整对话，按编号看前后轮。"""
    with closing(sqlite3.connect(harness.DB)) as c:return turn_index.page(c,history.reveal,query=query,item=item,offset=offset,limit=limit,sort=sort,day=day,topic=topic)
@app.tool()
def memory_associations(item:str='',offset:int=0,limit:int=10)->dict:
    """查关联问答和纠正线索。"""
    with closing(sqlite3.connect(harness.DB)) as c:return association.page(c,history.reveal,item=item,offset=offset,limit=limit)
@app.tool()
def memory_home()->dict:
    """自动生成本项目近期简报。"""
    if project_store.resolve(project,client)[1]!=hosts:sync()
    elif len(hosts)>1 and current_runtime():
        ingest_sessions()
        if managed:takeover.publish_live(harness.DB,project)
        refresh_panel()
    if managed:
        with closing(sqlite3.connect(harness.DB)) as c:
            if takeover.get(c,'status')=='live':
                return dict(brief=takeover.render(c,project),events=trae_stream.events(c,limit=8),
                            capture=trae_stream.diagnostics(c))
    import briefing
    with closing(sqlite3.connect(harness.DB)) as c,c:
        briefing.refresh(c,history.protect,history.reveal)
        result=briefing.load(c,history.reveal)
        if len(hosts)>1:result['brief']=takeover.work_brief(c,project)
        return result
@app.tool()
def memory_search(query:str='',item_id:int=0,offset:int=0,archive:bool=False)->dict:
    """本项目知识。按关键词查来源、行号与正文偏移，按编号分页展开。archive 包含旧版。"""
    with closing(sqlite3.connect(harness.DB)) as c:return takeover.search(c,query,item_id,offset,archive)
if managed:
    @app.tool()
    def memory_record(problem:str,solution:str,evidence:str,remaining:str,source:str)->dict:
        """归档本项目工程经验，列明来源、验证及剩余事项。禁止录入私密资料。"""
        fields=[problem,solution,evidence,remaining,source]
        if any(not s.strip() or takeover.PRIVATE.search(s) or len(s)>2000 for s in fields):return {'error':'检查必填项、长度和隐私'}
        raw='\n'.join(k+' '+s for k,s in zip(['问题','处理','验证','待核实','出处'],fields)).encode()
        with closing(sqlite3.connect(harness.DB)) as c,c:
            if takeover.get(c,'status')!='live':return {'error':'项目未接管'}
            i=takeover.add(c,'record/'+takeover.digest(raw)[:16],'经验',raw)
        if current_runtime():takeover.sync(harness.DB,project)
        refresh_panel()
        return {'id':i}
sync()
if '--import' in sys.argv:
    with closing(sqlite3.connect(harness.DB)) as c:print('messages',c.execute('select count(*) from messages').fetchone()[0])
else:
    import threading,time
    def monitor():
        while True:
            time.sleep(30)
            if not current_runtime():return
            try:sync()
            except Exception as e:print(type(e).__name__,file=sys.stderr)
    threading.Thread(target=monitor,daemon=True).start()
    app.run(transport='stdio')
