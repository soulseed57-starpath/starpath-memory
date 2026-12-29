"""Project-scoped TRAE v2 stream receipts. A completed stream is not a transcript."""
from datetime import datetime,timezone
import hashlib,json
import history_store as history
import takeover
from functools import lru_cache

def key(value):
    return hashlib.sha256(str(value).encode()).hexdigest()

def schema(c):
    c.execute('''CREATE TABLE IF NOT EXISTS solo_stream(
        agent TEXT PRIMARY KEY,session TEXT NOT NULL,source INTEGER NOT NULL,
        started TEXT NOT NULL,finished TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'started',
        title BLOB, UNIQUE(session,agent))''')
    c.execute('CREATE TABLE IF NOT EXISTS solo_title(session TEXT PRIMARY KEY,title BLOB)')
    c.execute('CREATE TABLE IF NOT EXISTS solo_cursor(file TEXT PRIMARY KEY,pos INTEGER,created INTEGER,head TEXT)')
    c.execute('CREATE INDEX IF NOT EXISTS solo_source ON solo_stream(source)')

def stamp(ms):
    return datetime.fromtimestamp(int(ms)/1000,timezone.utc).isoformat()

def ingest(c,logs):
    # Only session IDs already linked to this project's workspaceStorage are eligible.
    schema(c)
    origins={}
    for source,session in c.execute('SELECT source,session FROM trae_origin'):
        origins.setdefault(source,set()).add(session)
    for sid, in c.execute("SELECT id FROM sessions WHERE id LIKE 'trae:live:%'"):
        origins.setdefault(sid.split(':')[-1],set()).add(sid)
    if not origins:return
    # Import-only installations also persist the stream cursor before takeover.
    takeover.schema(c)
    # A newly visible workspace input can lag behind the corresponding log entry.
    marker=key(sorted((k,sorted(v)) for k,v in origins.items()))
    if takeover.get(c,'stream_sources')!=marker:
        # Revisit only the current renderer after a new workspace row appears.
        c.execute("DELETE FROM solo_cursor WHERE file IN (SELECT file FROM solo_cursor ORDER BY created DESC LIMIT 3)")
        takeover.put(c,'stream_sources',marker)
    for path in sorted(logs.glob('*/window*/renderer*.log')):
        if path.resolve()!=path:continue
        try:
            with path.open('rb') as stream:
                stat=path.stat()
                name=key(path)
                head=key(stream.readline(256))
                prev=c.execute('SELECT pos,created,head FROM solo_cursor WHERE file=?',(name,)).fetchone()
                start=prev[0] if prev and prev[1:]==(stat.st_ctime_ns,head) and prev[0]<=stat.st_size else 0
                if start==stat.st_size:continue
                stream.seek(start)
                pos=start
                for raw in stream:
                    if not raw.endswith(b'\n'):break
                    pos+=len(raw)
                    if b'[ai-chat/v2]' not in raw:continue
                    if not any(x in raw for x in (b'[MetadataHandler] received metadata ',b'[stream-diagnostics][done] done received ',b'event: session_updated ')):continue
                    try:
                        data=json.loads(raw[raw.index(b'{'):])
                        if not isinstance(data,dict):continue
                        sid=key(data.get('sessionId') or data.get('chat_session_id') or '')
                        if sid not in origins:continue
                        if b'[MetadataHandler] received metadata ' in raw:
                            bind(c,sid,origins[sid],data)
                        elif b'event: session_updated ' in raw:
                            title=data.get('title')
                            if isinstance(title,str) and title and not takeover.PRIVATE.search(title):
                                prior=c.execute('SELECT title FROM solo_title WHERE session=?',(sid,)).fetchone()
                                if not prior or history.reveal(prior[0])!=title[:100]:
                                    c.execute('INSERT OR REPLACE INTO solo_title VALUES(?,?)',(sid,history.protect(title[:100])))
                        else:
                            status=data.get('payloadStatus')
                            if status not in ('completed','cancelled','canceled','failed','error','aborted','interrupted'):continue
                            finished=datetime.fromisoformat(raw.split(b' ',1)[0].decode()).astimezone(timezone.utc).isoformat()
                            c.execute('UPDATE solo_stream SET finished=?,status=? WHERE session=? AND agent=? AND started<=?',
                                      (finished,status,sid,key(data.get('agentMessageId')),finished))
                    except (ValueError,TypeError,OverflowError,AttributeError,OSError):continue
                c.execute('INSERT OR REPLACE INTO solo_cursor VALUES(?,?,?,?)',(name,pos,stat.st_ctime_ns,head))
        except OSError:continue

def bind(c,sid,allowed,data):
    if not data.get('message_id') or data.get('sessionId')!=data.get('session_id'):return
    parts=(data.get('user_message_context') or {}).get('parsed_query') or []
    if not isinstance(parts,list):return
    text=' '.join(p for p in parts if isinstance(p,str)).strip()
    if not text or takeover.PRIVATE.search(text):return
    started=stamp(data.get('chat_start_time') or data.get('created_at'))
    agent=key(data['message_id'])
    if c.execute('SELECT 1 FROM solo_stream WHERE agent=?',(agent,)).fetchone():return
    for session in sorted(allowed,key=lambda s:not s.startswith('trae:live:')):
        rows=c.execute("SELECT id,body,stamp FROM messages WHERE session=? AND role='user' ORDER BY pos DESC",(session,))
        for i,blob,old in rows:
            if history.reveal(blob).strip()!=text:continue
            if old and session.startswith('trae:live:') and abs((datetime.fromisoformat(started)-datetime.fromisoformat(old)).total_seconds())>90:continue
            c.execute('INSERT INTO solo_stream(agent,session,source,started) VALUES(?,?,?,?)',(agent,sid,i,started))
            if not old:c.execute("UPDATE messages SET stamp=? WHERE id=? AND stamp=''",(started,i))
            return

def events(c,item=None,limit=30,before=None):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='solo_stream'").fetchone():return []
    result=[]
    decode_title=lru_cache(maxsize=128)(history.reveal)
    for i,started,finished,status,title,body,session,pos in c.execute("""
        SELECT e.source,e.started,e.finished,e.status,t.title,m.body,m.session,m.pos
        FROM solo_stream e JOIN messages m ON m.id=e.source LEFT JOIN solo_title t ON t.session=e.session
        WHERE (? IS NULL OR e.source=?) AND (? IS NULL OR e.started<?) ORDER BY e.started DESC LIMIT ?""",(item,item,before,before,limit)):
        answer=c.execute("SELECT id,role FROM messages WHERE session=? AND pos>? ORDER BY pos LIMIT 1",(session,pos)).fetchone()
        result.append(dict(source=i,started=started,finished=finished,status=status,
                           title=decode_title(title) if title else history.reveal(body)[:66],
                           reply=answer[0] if answer and answer[1]=='assistant' else None))
    return result

def diagnostics(c):
    schema_ready=c.execute("SELECT 1 FROM sqlite_master WHERE name='solo_stream'").fetchone()
    if not schema_ready:return {}
    return dict(sessions=c.execute("SELECT count(distinct session) FROM solo_stream").fetchone()[0],
                streams=c.execute("SELECT count(*) FROM solo_stream WHERE status='completed'").fetchone()[0],
                stopResult=takeover.get(c,'stop_result'),
                hookPrompt=takeover.get(c,'hook_prompt'),hookStop=takeover.get(c,'hook_stop'))

def label(event):
    dt=datetime.fromisoformat(event['started']).astimezone()
    when=dt.strftime('%m-%d %H:%M:%S')
    if event['finished']:when+='–'+datetime.fromisoformat(event['finished']).astimezone().strftime('%H:%M:%S')
    status={'started':'已发起，结束状态未知','completed':'回复已结束'}.get(event['status'],'中断或失败')
    if event['reply']:status+=f" · 正文 #{event['reply']}"
    elif event['status']=='completed':status+=' · 正文未采集'
    return f"{when} · #{event['source']} {event['title']} · {status}"
