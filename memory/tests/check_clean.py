"""Exercise unpacked releases without accessing real accounts or histories."""
from pathlib import Path
import json,os,sqlite3,sys,subprocess,tempfile,shutil,hashlib,tomllib
from contextlib import closing
from zipfile import ZipFile
base=Path(__file__).resolve().parents[1]
sandbox=tempfile.TemporaryDirectory(prefix='starpath-release-')
root=Path(sandbox.name).resolve()
env=dict(os.environ,APPDATA=str(root/'roam'),LOCALAPPDATA=str(root/'local'),DSH_HOME=str(root/'dsh'),CODEX_HOME=str(root/'codex'))
for kind in ['codex','dsh']:(root/kind/'sessions').mkdir(parents=True)
# Legacy migration is a first-install operation. Test each adapter on a fresh
# project. check_handoff.py exercises multiple adapters in the same project.
for folder in ('work-codex','work-dsh','work-trae','other'):
    p=root/folder
    p.mkdir()
    q='请核对这份历史记录 '+folder
    a='已经核对本次数据 '+folder
    records=[dict(type='session_meta',payload=dict(id=folder,cwd=str(p)))]
    for role,t in [('user',q),('assistant',a)]:
        records.append(dict(type='response_item',timestamp='2026-11-28T10:00:00Z',payload=dict(role=role,content=[dict(type='input_text' if role=='user' else 'output_text',text=t)])))
    (root/'codex/sessions'/('rollout-'+folder+'.jsonl')).write_text(''.join(json.dumps(x)+'\n' for x in records))
    frames=[dict(type='session',id=folder,cwd=str(p)),dict(type='user/message',seq=1,time=1700000000000,data=dict(source=dict(kind='user'),content=[dict(type='text',text=q)])),dict(type='assistant/message',seq=2,time=1700000001000,data=dict(message=dict(content=[dict(type='text',text=a)])))]
    packed=subprocess.run(['node','-e',"process.stdout.write(require('node:zlib').zstdCompressSync(require('node:fs').readFileSync(0)))"],input='\n'.join(map(json.dumps,frames)).encode(),capture_output=True,check=True)
    (root/'dsh/sessions'/(folder+'.jsonl.zstd')).write_bytes(packed.stdout)
    w=root/'roam/Trae CN/User/workspaceStorage'/folder
    w.mkdir(parents=True)
    (w/'workspace.json').write_text(json.dumps(dict(folder=p.as_uri())))
    with closing(sqlite3.connect(w/'state.vscdb')) as c,c:
        c.execute('create table ItemTable(key,value)')
        c.execute('insert into ItemTable values(?,?)',('icube-ai-agent-storage-input-history',json.dumps([dict(inputText=q)])))
for product,dest in [('codex','codex'),('dsh','dsh'),('TRAE','local/Trae')]:
    target=root/(product+'.pyz')
    shutil.copyfile(base/'plus'/product/'memory.pyz',target)
    project=root/('work-'+product.lower())
    key=hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:20]
    legacy=root/dest/'persistent-memory'/key
    legacy.mkdir(parents=True)
    with ZipFile(target) as package:
        (legacy/'data.db').write_bytes(package.read('empty.db'))
    with closing(sqlite3.connect(legacy/'data.db')) as c,c:
        c.execute('create table migration_probe(value)')
        c.execute('insert into migration_probe values(?)',(product,))
    local=project/('.'+product.lower())
    local.mkdir()
    args=['-I','-X','utf8',str(legacy/'old/external.py'),product.lower(),str(project)]
    if product=='codex':
        (local/'config.toml').write_text('# keep\n[mcp_servers.persistent-memory]\ncommand = '+json.dumps(sys._base_executable)+'\nargs = '+json.dumps(args)+'\n','utf8')
    elif product=='TRAE':
        (local/'mcp.json').write_text(json.dumps({'mcpServers':{'other':{},'persistent-memory':{'args':args}}}),'utf8')
    for n in range(2):
        subprocess.run([sys.executable,'-I','-X','utf8',target,project],cwd=root,env=env,check=True)
        db=project/('.'+product.lower())/'memory/data.db'
        with closing(sqlite3.connect(db)) as c,c:
            assert c.execute('select value from migration_probe').fetchone()==(product+'!'*n,)
            c.execute("update migration_probe set value=value||'!'")
            assert c.execute('select distinct project from sessions').fetchall()==[(str(project),)]
            counts=[c.execute('select count(*) from '+table).fetchone()[0] for table in ('messages','qa_turns','qa_pending')]
            print(product,n,counts,flush=True)
            assert counts==([1,0,1] if product=='TRAE' else [2,1,0])
    with closing(sqlite3.connect(legacy/'data.db')) as c:
        assert c.execute('select value from migration_probe').fetchone()==(product,)
    if product=='codex':
        config=(local/'config.toml').read_text('utf8')
        assert config.startswith('# keep')
        spec=tomllib.loads(config)['mcp_servers']['persistent-memory']
    elif product=='TRAE':
        servers=json.loads((local/'mcp.json').read_bytes())['mcpServers']
        assert 'other' in servers
        spec=servers['persistent-memory']
    else:
        patch=next((local/'profiles').glob('*/cordis.patch.yml'))
        spec=json.loads(patch.read_bytes())[0]['config']['servers']['persistent-memory']
        assert not (root/'dsh/profiles').exists()
    assert Path(spec['args'][3]).parent.parent==db.parent
    assert subprocess.run([sys.executable,*spec['args'][:-1],root/'other','--import'],env=env).returncode!=0


# Exercise the packaged MCP transport, then reopen its project projection.
import asyncio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters,stdio_client

async def exercise_plan(db,client):
    runtime=next(db.parent.glob('*/external.py'))
    spec=StdioServerParameters(command=sys.executable,env=env,
        args=['-I','-X','utf8',str(runtime),client,str(db.parents[2])])
    with closing(sqlite3.connect(db)) as c:
        source=c.execute("select id from messages where role='user'").fetchone()[0]
    async with stdio_client(spec) as (read,write), ClientSession(read,write) as session:
        await session.initialize()
        async def call(name,**kw):
            result=await session.call_tool(name,kw)
            assert not result.is_error,name
            return result.structured_content or json.loads(result.content[0].text)
        title="复核示例控件"
        result=await call('memory_append',item=source,reason='待办',thought=title,token='plan')
        assert result['status']=='empty' and result['task']==title
        assert title in str(await call('memory_home'))
    print(client,'MCP plan OK')

for product,dest in [('codex','codex'),('dsh','dsh'),('trae','local/Trae')]:
    asyncio.run(exercise_plan(root/('work-'+product)/('.'+product.lower())/'memory/data.db',product))
sandbox.cleanup()
