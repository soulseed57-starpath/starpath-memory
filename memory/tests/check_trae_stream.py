"""Exercise late session binding and completed streams independently of text capture."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys, sqlite3, json
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'plus'/d) for d in ('','core')]
import trae_stream as ts
with TemporaryDirectory() as tmp:
    tmp=Path(tmp).resolve()
    log=Path(tmp)/'20261229T040000/window1/renderer.log'
    log.parent.mkdir(parents=True)
    c=sqlite3.connect(':memory:')
    c.executescript("""CREATE TABLE sp_state(k TEXT PRIMARY KEY,v BLOB);
    CREATE TABLE sessions(id TEXT);
    CREATE TABLE messages(id INTEGER PRIMARY KEY,session TEXT,pos INTEGER,body BLOB,stamp TEXT,role TEXT);
    CREATE TABLE trae_origin(source TEXT,session TEXT);""")
    c.execute("insert into messages values(17,'local',0,?,'','user')",(ts.history.protect('单次验收'),))
    c.execute("insert into trae_origin values(?,'local')",(ts.key('here'),))
    def line(label,**data):
        return '2026-12-29T04:31:39.279+08:00 [info] [ai-chat/v2] '+label+' '+json.dumps(data)+'\n'
    def meta(sid,mid,text):
        return line('[MetadataHandler] received metadata',sessionId=sid,session_id=sid,message_id=mid,created_at=1798489864719,user_message_context={'parsed_query':[text]})
    def done(mid):
        return line('[stream-diagnostics][done] done received',sessionId='here',agentMessageId=mid,payloadStatus='completed')
    log.write_text(meta('other','1','单次验收')+meta('here','2','错误内容')+
        line('event: session_updated',chat_session_id='here',title='正确标题')+
        meta('here','3','单次验收')+done('2')+done('3')[:32],'utf8')
    ts.ingest(c,Path(tmp))
    assert not ts.events(c,before='2026-12-28') and ts.events(c,before='2026-12-29')
    assert len(ts.events(c))==1 and ts.events(c)[0]['status']=='started'
    with log.open('a',encoding='utf8') as stream:stream.write(done('3')[32:]+done('3'))
    for _ in range(2):
        ts.ingest(c,Path(tmp))
        event,=ts.events(c)
        assert event['status']=='completed' and event['source']==17 and event['title']=='正确标题'
        assert event['reply'] is None and '正文未采集' in ts.label(event)
        assert not c.execute("select count(*) from messages where role='assistant'").fetchone()[0]
    print('PASS: project isolation, exact prompt, partial writes, completion id, replay, no invented reply')

