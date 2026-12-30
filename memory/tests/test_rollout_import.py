import json
import sqlite3
from contextlib import closing
from pathlib import Path

import harness
import history_store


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
