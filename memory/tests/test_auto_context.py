"""Engineering checks for automatic context, not a recall benchmark."""
import json
import sqlite3
import sys
from pathlib import Path

import association
import briefing
import harness

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'plus'))
import takeover


def test_auto_context_and_interruption(tmp_path,monkeypatch):
    c=sqlite3.connect(':memory:')
    monkeypatch.setattr(harness,'ROOT',tmp_path)
    c.executescript("""
        CREATE TABLE sessions(id,project,local,cursor);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,session,pos,stamp,role,phase,body);
        CREATE VIEW readable_messages AS SELECT * FROM messages;
        CREATE TABLE reflections(id,parent,body);
        CREATE TABLE user_signals(source,correction);
    """)
    c.executemany('INSERT INTO sessions VALUES(?,?,1,0)',[('a',str(tmp_path)),('b','other')])
    def msg(i,phase,text,session='a'):
        c.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                  (i,session,i,'2026-12-28T08:00:00+00:00','user' if phase=='user' else 'assistant',phase,text.encode()))
    msg(1,'final_answer','网格刷新已确认')
    msg(2,'user','网格刷新不对，保留旧列')
    msg(3,'final_answer','网格刷新跨库内容','b')
    c.execute('INSERT INTO user_signals VALUES(2,1)')
    for i,text in [(1,'以前的依据'),(3,'异项目备注')]:
        c.execute('INSERT INTO reflections VALUES(?,?,?)',(i,i,json.dumps(dict(reason='网格刷新',thought=text)).encode()))
    briefing.refresh(c,str.encode,bytes.decode)
    def view():return briefing.load(c,bytes.decode)['markdown']
    first=view()
    assert '以前的依据' in first and '异项目备注' not in first and '仅有请求' not in first
    assert '疑似纠正' in first and '原答#1' in first
    before=c.total_changes
    msg(4,'commentary','未完成，还差核对网格刷新。\n测试：已通过临时检查')
    briefing.refresh(c,str.encode,bytes.decode)
    assert c.total_changes==before+1  # No digest write for a progress event.
    assert 4 not in {r[0] for r in briefing.read(c,bytes.decode)}
    assert view()==first
    msg(5,'final_answer','已改读取路径\n验证：仅单测\n阻碍：缺设备\n下一步：联调')
    rendered=view()
    assert all(rendered.count(word)==1 for word in ('已改读取路径','仅单测','缺设备','联调'))
    assert '临时检查' not in rendered and '还差核对' not in rendered
    assert not association.prepare(c,bytes.decode,tmp_path,'另一个话题',handoff=False)


def test_scope_and_disagreement(tmp_path,monkeypatch):
    monkeypatch.setattr(takeover,'protect',str.encode)
    monkeypatch.setattr(takeover,'reveal',bytes.decode)
    root=tmp_path/'project'
    sub=root/'component'/'guide'
    sub.mkdir(parents=True)
    (root/'AGENTS.md').write_text('# 入门\n## 保存路径\n必须在本地写入','utf8')
    (sub/'AGENTS.md').write_text('## 保存路径\n禁止在本地写入\n修复：调整输出目录','utf8')
    (sub/'old.rst').write_text('待验证：旧内容兼容性','utf8')
    takeover.sync(tmp_path/'data.db',root,True)
    text=(root/'AGENTS.md').read_text('utf8')
    assert '同题异文' in text and 'component/guide/AGENTS.md' in text
    assert '调整输出目录' in text and '旧内容兼容性' in text


def test_evidence_change(tmp_path,monkeypatch):
    monkeypatch.setattr(takeover,'protect',str.encode)
    monkeypatch.setattr(takeover,'reveal',bytes.decode)
    root=tmp_path/'project'
    root.mkdir()
    db=tmp_path/'data.db'
    (root/'AGENTS.md').write_text('依据 src.py 第 1 行','utf8')
    source=root/'src.py'
    source.write_text('x=1','utf8')
    takeover.sync(db,root,True)
    source.write_text('x=2','utf8')
    takeover.sync(db,root)
    assert '依据已变化' in (root/'AGENTS.md').read_text('utf8')
    from contextlib import closing
    with closing(sqlite3.connect(db)) as c:
        assert '依据已变化' in takeover.search(c,item_id=1)['basis']


def test_goal_evidence_gate():
    import todos
    def decide(role,action,quote,source=1):
        def generate(*args,**kwargs):
            return dict(changes=[dict(source=source,action=action,quote=quote,message=2,plan='任务｜执行')])
        return todos.judge([(2,role,'核验剩余步骤')],{1:'原计划｜核验'},[],generate)
    assert not decide('commentary','完成','核验剩余步骤')
    assert not decide('final_answer','取消','核验剩余步骤')
    assert not decide('user','取消','不存在的证据')
    assert not decide('final_answer','交办','核验剩余步骤',2)
    assert 1 in decide('user','继续','核验剩余步骤')
    assert todos.POLICY not in briefing.markdown({})
    def unresolved(*args,**kwargs):
        return dict(changes=[dict(source=2,action='交办',message=2,quote='把这项检查',plan='这项检查｜执行')])
    assert not todos.judge([(2,'user','把这项检查加到下周交接')],{},[],unresolved)


def test_status_cannot_borrow_assistant_plan():
    import todos
    def generate(*args,**kwargs):
        return dict(changes=[dict(source=4,action='交办',message=4,quote='进度如何了',plan='检查队列｜核对日志')])
    assert not todos.judge([(4,'user','进度如何了'),(5,'commentary','我要检查队列')],{},[],generate)

def test_project_note_reference_and_retries(tmp_path,monkeypatch):
    import history_store as store
    import pytest
    monkeypatch.setattr(harness,'PROJECT',tmp_path,raising=False)
    monkeypatch.setattr(store,'protect',str.encode)
    monkeypatch.setattr(store,'reveal',bytes.decode)
    monkeypatch.setattr(store.inverted,'update',lambda *args:None)
    c=sqlite3.connect(':memory:')
    c.executescript("""
        CREATE TABLE sessions(id,project,local);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,session,role,phase);
        INSERT INTO messages VALUES(1,'a','user',''),(2,'a','assistant',''),(3,'b','user','');
    """)
    c.executemany('INSERT INTO sessions VALUES(?,?,1)',[('a',str(tmp_path)),('b',str(tmp_path/'other'))])
    for token in ('a','a','b'):
        result=store.append_note(c,1,'用户设想｜#1','保留两版，尚待讨论',token)
        assert result['id']==result['parent']==1
    for ref,body in [(2,'来源错误'),(3,'其他项目'),(1,'密码'),(1,'自动记忆简报'),(1,'')]:
        with pytest.raises(ValueError):
            store.append_note(c,1,f'用户确认｜#{ref}',body)
    assert len(store.project_notes(c,bytes.decode,tmp_path))==1
    assert not store.project_notes(c,bytes.decode,tmp_path/'other')
    assert c.execute('SELECT count(*) FROM reflections').fetchone()==(1,)
