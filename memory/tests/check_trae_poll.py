"""Exercise TRAE input polling and restart with synthetic data only in a disposable workspace."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def exercise(tmp):
    root = tmp / '隔离验收'
    root.mkdir()
    env = dict(os.environ, LOCALAPPDATA=str(tmp), APPDATA=str(tmp))
    exe = Path(__file__).resolve().parents[1] / 'plus/TRAE/memory.pyz'
    subprocess.run([sys.executable, '-I', '-X', 'utf8', str(exe), str(root), '--takeover'],
                   env=env, check=True)
    spec = json.loads((root / '.trae/mcp.json').read_bytes())['mcpServers']['persistent-memory']
    work = tmp / 'Trae CN/User/workspaceStorage/test'
    work.mkdir(parents=True)
    (work / 'workspace.json').write_text(json.dumps(dict(folder=root.as_uri())), 'utf8')
    for attempt in range(2):
        async with stdio_client(StdioServerParameters(**spec, env=env)) as (read, write), ClientSession(read, write) as client:
            await client.initialize()

            async def call(name, **kw):
                r = await client.call_tool(name, kw)
                assert not r.is_error, name
                return r.structured_content or json.loads(r.content[0].text)

            if not attempt:
                assert (await call('memory_recall'))['total'] == 0
                with closing(sqlite3.connect(work / 'state.vscdb')) as c, c:
                    c.execute('CREATE TABLE ItemTable(key TEXT,value TEXT)')
                    rows = [dict(sessionId=i, inputText='请核对隔离验收样本') for i in ('A','B')]
                    c.execute('INSERT INTO ItemTable VALUES(?,?)', ('icube-ai-agent-storage-input-history',json.dumps(rows)))
                (root / 'docs').mkdir()
                (root / 'docs/test.md').write_text('待核对：文档增量样本','utf8')
                await asyncio.sleep(35)
            assert (await call('memory_recall'))['total'] == 1
            assert (await call('memory_recall',query='隔离验收'))['total'] == 1
            assert (await call('memory_search',query='文档增量样本'))['total'] == 1
            assert (await call('memory_search',query='隔离验收样本'))['total'] == 0
            brief = (await call('memory_home'))['brief']
            assert '文档增量样本' in brief
            # Untimed input is quoted as evidence, never presented as a result.
            assert '无时间输入样本，时序未知' in brief and '仅有请求，未见处理结果。' in brief
            assert '请核对隔离验收样本' not in brief.split('## 问题与解决经验',1)[1]
            print('restart' if attempt else 'poll','one input, one document, no automatic completion claim')


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        asyncio.run(exercise(Path(temp)))
