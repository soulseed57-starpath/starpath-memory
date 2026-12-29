"""End-to-end project memory tests. Only use synthetic messages in temporary projects."""
import asyncio,json,os,sqlite3,subprocess,sys,tomllib
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters,stdio_client

base=Path(__file__).resolve().parents[1]/'plus'
async def verify(root,env,real=False):
    receipt=None
    for host in ['codex','trae','dsh']:
        if not (root/('.'+host)/'memory/.project').exists():continue
        directory=root/('.'+host)
        if host=='dsh':
            patch=next((directory/'profiles').glob('persistent-memory-*/cordis.patch.yml'))
            config=json.loads(patch.read_bytes())[0]['config']['servers']
        elif host=='codex':config=tomllib.loads((directory/'config.toml').read_text('utf8'))['mcp_servers']
        else:config=json.loads((directory/'mcp.json').read_bytes())['mcpServers']
        spec=config['persistent-memory']
        async with stdio_client(StdioServerParameters(command=spec['command'],args=spec['args'],env=env)) as (r,w), ClientSession(r,w) as client:
            await client.initialize()
            async def call(name,**kw):
                result=await client.call_tool(name,kw)
                assert not result.is_error,result.content[0].text[:150]
                return result.structured_content or json.loads(result.content[0].text)
            brief=(await call('memory_home'))['brief']
            assert 'memory_record' in {t.name for t in (await client.list_tools()).tools}
            offset=0
            pages=[]
            while offset is not None:
                page=await call('memory_search',item_id=1,offset=offset)
                pages.append(page['text'])
                offset=page['next_offset']
            import hashlib
            assert hashlib.sha256(''.join(pages).encode()).hexdigest()==page['sha']
            if receipt:assert page['sha']==receipt
            receipt=page['sha']
            if real:
                from contextlib import closing
                import re
                shared=next(root/('.'+h)/'memory/data.db' for h in ('trae','codex','dsh') if (root/('.'+h)/'memory/data.db').exists())
                with closing(sqlite3.connect(shared.as_uri()+'?mode=ro',uri=True)) as db:
                    latest=db.execute("SELECT id FROM messages WHERE role='user' AND stamp!='' ORDER BY stamp DESC,id DESC LIMIT 1").fetchone()[0]
                    assert int(re.search(r'^最近提问 #(\d+)',brief,re.M)[1])==latest
                    for pattern in ('trae:%','dsh:%'):
                        row=db.execute("SELECT id FROM messages WHERE session LIKE ? AND phase='final_answer' ORDER BY stamp DESC,id DESC LIMIT 1",(pattern,)).fetchone()
                        if row:assert (await call('memory_recall',item=row[0]))['text']
                    assert (await call('memory_recall',item=latest))['text']
                    print(host,'latest request',latest)
            else:
                assert '接续蓝图' in brief and '已核验紫色' in brief and '不应出现' not in brief
                if (root/'.dsh/memory/.project').exists():assert '已核验蓝色' in brief
                if host=='codex':
                    await call('memory_append',item=1,reason='待办',thought='继续接续蓝图',token='test-plan')
                else:assert '继续接续蓝图' in brief
            print(host,'manual verified',len(pages),'pages, handoff OK')
            if host=='codex':
                output=subprocess.check_output([spec['command'],*spec['args'],'--read','1','0'],env=env)
                assert json.loads(output)['sha']==receipt

def trial(order):
    with TemporaryDirectory() as tmp:
        root=Path(tmp).resolve()/'双端 测试'
        root.mkdir()
        (root/'AGENTS.md').write_text('## 工程规则\n必须核对手册。','utf8')
        (root/'README.md').write_text('项目说明','utf8')
        env=dict(os.environ,APPDATA=tmp,LOCALAPPDATA=tmp,CODEX_HOME=tmp,DSH_HOME=str(root/'.dsh'),MEMORY_DSH_SOURCE='')
        def install(host):
            subprocess.run([sys.executable,'-I','-X','utf8',base/host/'memory.pyz',root,*(['--takeover'] if host=='TRAE' else [])],env=env,check=True)
        for name in order:install(name)
        assert len(list(root.glob('.*/memory/data.db')))==1
        def send(kind,**kwargs):
            return subprocess.check_output([sys.executable,'-I','-X','utf8',root/'.trae/memory/trae_hook.py'],env=env,input=json.dumps(dict(session_id='first',cwd=str(root),hook_event_name=kind,**kwargs)).encode())
        send('UserPromptSubmit',prompt='接续蓝图')
        send('Stop',last_assistant_message='蓝图已完成')
        sessions=Path(tmp)/'sessions'
        sessions.mkdir()
        for folder,name in [(root,'本项目'),(root.parent,'不应出现')]:
            lines=[dict(type='session_meta',payload=dict(id=name,cwd=str(folder)))]
            for phase,body in [('user',name+'接续蓝图'),('commentary','仅有进度'),('final_answer',name+'已核验紫色')]:
                role='user' if phase=='user' else 'assistant'
                lines.append(dict(type='response_item',timestamp=datetime.now(timezone.utc).isoformat(),payload=dict(role=role,phase=phase,content=[dict(type='input_text' if role=='user' else 'output_text',text=body)])))
            (sessions/('rollout-'+name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in lines),'utf8')
        if 'dsh' in order:
            folder=root/'.dsh/sessions'
            folder.mkdir(parents=True,exist_ok=True)
            for target,token in [(root,'已核验蓝色'),(root.parent,'不应出现')]:
                rows=[dict(type='session',id=token,cwd=str(target)),
                      dict(type='user/message',seq=1,time=1700000000000,data=dict(source=dict(kind='user'),content=[dict(type='text',text='DSH 接续蓝图')])),
                      dict(type='assistant/message',seq=2,time=1700000001000,data=dict(message=dict(content=[dict(type='text',text=token)])))]
                packed=subprocess.check_output(['node','-e',"process.stdout.write(require('node:zlib').zstdCompressSync(require('node:fs').readFileSync(0)))"],input='\n'.join(map(json.dumps,rows)).encode())
                (folder/(token+'.jsonl.zstd')).write_bytes(packed)
        ctx=json.loads(send('UserPromptSubmit',prompt='接续蓝图，继续'))['hookSpecificOutput']['additionalContext']
        assert '已核验紫色' in ctx and '不应出现' not in ctx
        if 'dsh' in order:assert '已核验蓝色' in ctx
        asyncio.run(verify(root,env))
        # Simulate an already running service from a prior installation.
        marker=root/'.codex/memory/runtime.version'
        active=marker.read_bytes()
        before=(root/'AGENTS.md').read_bytes()
        marker.write_bytes(b'0000000000000000')
        script=marker.parent/active.decode()/'external.py'
        try:
            subprocess.run([sys.executable,'-I','-X','utf8',script,'codex',root],input=b'',env=env,check=True)
            assert (root/'AGENTS.md').read_bytes()==before
        finally:marker.write_bytes(active)
        with closing(sqlite3.connect(next(root.glob('.*/memory/data.db')))) as db:
            assert db.execute('select count(*) from messages').fetchone()==((8 if 'dsh' in order else 6),)
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
if __name__=='__main__':
    if len(sys.argv)>1:asyncio.run(verify(Path(sys.argv[1]),dict(os.environ),True))
    else:
        for order in [('dsh','codex','TRAE'),('TRAE','dsh','codex'),('codex','TRAE','dsh'),('TRAE','codex'),('codex','TRAE')]:
            print(order,flush=True)
            trial(order)
