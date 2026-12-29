"""One project store, retaining the original managed manual and stable IDs."""
import hashlib,os,sqlite3
from pathlib import Path
from contextlib import closing
import history_store as history
import takeover

def bound(project,host):
    key=hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:20]
    home=project/('.'+host)/'memory'
    tag=home/'.project'
    if not tag.exists():return None
    for path in (home,tag,home/'data.db',home/'data',home/'data/turns.jsonl'):
        if path.resolve()!=path:raise ValueError('拒绝链接路径')
    if tag.read_text('utf8')!=host+':'+key:
        raise ValueError('项目绑定不匹配')
    return home


def resolve(project,client):
    hosts={name:home for name in ('trae','codex','dsh') if (home:=bound(project,name))}
    if client not in hosts:raise ValueError('缺少项目绑定')
    # New installations have only one physical file. Prefer the managed
    # manual if several independent pre-upgrade databases are present.
    for home in hosts.values():
        shared=home/'data.db'
        if not shared.is_file():continue
        with closing(sqlite3.connect(shared.as_uri()+'?mode=ro',uri=True)) as check:
            if check.execute("SELECT 1 FROM sqlite_master WHERE name='sp_state'").fetchone():
                if takeover.get(check,'root',str(project))!=str(project):raise ValueError('项目不匹配')
        return shared,hosts
    raise ValueError('缺少项目记忆库')

def merge_adapter(c,project,host):
    """Keep original IDs stable. Map independent stores by session and position."""
    marker=host+'_joined'
    if takeover.get(c,marker):return
    import re,todos
    old=bound(project,host)/'data.db'
    if not old.exists() or Path(c.execute('PRAGMA database_list').fetchone()[2])==old:
        takeover.put(c,marker,'1')
        return
    with closing(sqlite3.connect(old.as_uri()+'?mode=ro',uri=True)) as src:
        src.execute('BEGIN')
        ids={}
        for sid,root,local in src.execute('SELECT id,project,local FROM sessions'):
            if not local or Path(root).resolve()!=project or sid.startswith('trae:'):
                raise ValueError('旧会话项目不匹配')
            c.execute('INSERT OR IGNORE INTO sessions VALUES(?,?,1,0)',(sid,str(project)))
        for mid,sid,pos,stamp,role,phase,topics,body in src.execute('SELECT * FROM messages ORDER BY id'):
            c.execute('INSERT OR IGNORE INTO messages(session,pos,stamp,role,phase,topics,body) VALUES(?,?,?,?,?,?,?)',
                      (sid,pos,stamp,role,phase,topics,body))
            ids[mid]=c.execute('SELECT id FROM messages WHERE session=? AND pos=?',(sid,pos)).fetchone()[0]
        for parent,written,blob,token in src.execute('SELECT parent,written,body,token FROM reflections'):
            note=json.loads(history.reveal(blob))
            if history.note_label(note['reason']):
                note['reason']=re.sub(r'#(\d+)',lambda m:'#'+str(ids[int(m[1])]),note['reason'])
                blob=history.protect(json.dumps(note,ensure_ascii=False))
            c.execute('INSERT INTO reflections(parent,written,body,token) VALUES(?,?,?,?)',
                      (ids[parent],written,blob,token))
        if src.execute("SELECT 1 FROM sqlite_master WHERE name='request_notes'").fetchone():
            c.execute('CREATE TABLE IF NOT EXISTS request_notes(source INTEGER PRIMARY KEY,updated INTEGER,body BLOB)')
            for parent,updated,body in src.execute('SELECT * FROM request_notes'):
                todos.save(c,ids[parent],updated,history.reveal(body),history.protect,history.reveal,project)
        if src.execute("SELECT 1 FROM sqlite_master WHERE name='task_writes'").fetchone():
            c.execute('CREATE TABLE IF NOT EXISTS task_writes(token TEXT PRIMARY KEY,source INTEGER,digest TEXT)')
            for token,parent,digest in src.execute('SELECT * FROM task_writes'):
                c.execute('INSERT INTO task_writes VALUES(?,?,?)',(token,ids[parent],digest))
        takeover.put(c,marker,'1')

