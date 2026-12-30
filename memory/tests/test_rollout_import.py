import json
import sqlite3
from contextlib import closing
from pathlib import Path

import harness
import history_store
import briefing
import turn_index
import worklog


def test_progress_stays_in_timeline_and_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, 'DB', tmp_path / 'data.db', raising=False)
    monkeypatch.setattr(harness, 'ROOT', tmp_path)
    monkeypatch.setattr(harness, 'SESSIONS', tmp_path)
    path=tmp_path/'rollout-summary.jsonl'
    rows=[dict(type='session_meta',payload=dict(id='summary',cwd=str(tmp_path)))]
    progress='未完成，还差核对存仓时怎么选目标格。'
    final='存仓目标格已通过空仓测试。阻碍：真机离线。'
    for phase,text in [('user','请检查存仓目标格的选择逻辑'),('commentary',progress),('final_answer',final)]:
        role='user' if phase=='user' else 'assistant'
        rows.append(dict(type='response_item',timestamp='2026-12-30T00:00:00Z',
                         payload=dict(role=role,phase=phase,content=[dict(type='input_text' if role=='user' else 'output_text',text=text)])))
    path.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf8')
    with closing(sqlite3.connect(harness.DB)) as c:
        c.executescript((Path(harness.__file__).parents[1]/'schema.sql').read_text('utf8'))
        with c:
            harness.ingest(c,path,tmp_path)
        history_store.archive()
        reveal=history_store.reveal
        with c:
            briefing.refresh(c,history_store.protect,reveal)
            home=briefing.load(c,reveal)
            assert '还差核对' not in str(home) and '真机离线' in home['markdown']
            assert home['markdown'].count('存仓目标格已通过空仓测试')==1
            card,=turn_index.page(c,reveal,query='还差核对')['items']
            assert final in card['summary'] and '还差核对' not in card['summary']
            answer=turn_index.page(c,reveal,item=card['id'])['answer']
            assert progress in answer and final in answer
            assert any(row['kind']=='进展' for row in worklog.timeline(c,reveal)[0])


def test_damaged_rollout_and_partial_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, 'DB', tmp_path / 'data.db', raising=False)
    monkeypatch.setattr(harness, 'ROOT', tmp_path)
    monkeypatch.setattr(harness, 'SESSIONS', tmp_path)
    path = tmp_path / 'rollout-test.jsonl'
    header = json.dumps(dict(type='session_meta', payload=dict(id='test', cwd=str(tmp_path)))).encode() + b'\n'
    def message(text):
        return json.dumps(dict(type='response_item', timestamp='2026-12-30T00:00:00Z',
                               payload=dict(role='user', content=[dict(type='input_text', text=text)]))).encode()
    path.write_bytes(header + message('before') + b'\n1234 extra\n\xff\nnull\n' + message('after') + b'\n' + message('pending'))
    with closing(sqlite3.connect(harness.DB)) as c:
        c.executescript((Path(harness.__file__).parents[1] / 'schema.sql').read_text('utf8'))
        for expected in (2, 3, 3):
            with c:
                harness.ingest(c, path, tmp_path)
            history_store.archive()
            assert c.execute('SELECT count(*) FROM turns').fetchone() == (expected,)
            assert c.execute('SELECT count(*) FROM messages').fetchone() == (expected,)
            if expected == 2:
                with path.open('ab') as stream:
                    stream.write(b'\n')
                with c:
                    for table in ('sources', 'sessions'):
                        c.execute(f'UPDATE {table} SET cursor=?', (len(header) + 3,))
