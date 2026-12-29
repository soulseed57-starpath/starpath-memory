from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import os,sys,sqlite3,json,subprocess,hashlib
base=Path(__file__).resolve().parents[1]/'plus'
assert base.resolve().parts[-2:]==('memory','plus')
for name in ['codex','dsh','TRAE']:
    for path in (base/name).rglob('*'):
        if path.is_file() and path.suffix in {'.md','.json','.cmd','.py','.cjs','.html','.js','.svg'}:
            assert not any(term in path.read_text('utf8') for term in ('私人档案','个人档案','人格设定','identity_panel','?identity=')),path
    with ZipFile(base/name/'memory.pyz') as z:
        assert not any(Path(f).name in {'identity.js','identity_panel.py','data.db','AGENTS.md'} for f in z.namelist() if not f.startswith('lib/'))
        assert z.read('index.html')==(base/'index.html').read_bytes()
        for f in z.namelist():
            if f.startswith('lib/') or not f.endswith(('.py','.md','.json','.html')):continue
            data=z.read(f).decode()
            assert all(term not in data for term in ('私人档案','身份延续','我是谁','网页人格','LOCAL_IDENTITY','主人','人格设定')),f
        with sqlite3.connect(':memory:') as db:
            db.deserialize(z.read('empty.db'))
            for t, in db.execute("select name from sqlite_master where type='table'"):
                assert not db.execute('select count(*) from "'+t+'"').fetchone()[0]
    print(name,'clean')
with TemporaryDirectory() as tmp:
    root=Path(tmp)/'空白工程'
    root.mkdir()
    env=dict(os.environ,LOCALAPPDATA=tmp,APPDATA=tmp)
    cmd=[sys.executable,'-I','-X','utf8',str(base/'TRAE/memory.pyz'),str(root),'--takeover']
    subprocess.run(cmd,env=env,check=True)
    brief=(root/'AGENTS.md').read_bytes()
    assert all(word not in brief.decode() for word in ('个人档案','人格','身份','自我介绍','历史样例','未导入样例'))
    assert all(word in brief.decode() for word in ('内存','外存'))
    subprocess.run(cmd,env=env,check=True)
    assert brief==(root/'AGENTS.md').read_bytes()
    db=root/'.trae/memory/data.db'
    def snapshot():
        script=(db.parent/'panel-data.js').read_text('ascii')
        assert script.startswith('showMemory(') and script.endswith(');')
        return json.loads(script[11:-2])
    assert snapshot()['brief']==brief.decode() and snapshot()['inputs']==0
    from contextlib import closing
    with closing(sqlite3.connect(db)) as c:
        assert c.execute('SELECT count(*) FROM sp_docs').fetchone()[0]==1
        assert c.execute('SELECT count(*) FROM messages').fetchone()[0]==0
    print('empty install and reinstall OK')

    import asyncio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters,stdio_client
    async def exercise():
        spec=json.loads((root/'.trae/mcp.json').read_bytes())['mcpServers']['persistent-memory']
        async with stdio_client(StdioServerParameters(**spec,env=env)) as (read,write), ClientSession(read,write) as client:
            await client.initialize()
            async def call(name,**kw):
                result=await client.call_tool(name,kw)
                assert not result.is_error,name
                return result.structured_content or json.loads(result.content[0].text)
            record=dict(problem='示例控件重复响应',solution='移除重复注册',evidence='单次触发已通过',remaining='待复核键盘操作',source='临时验收')
            i=(await call('memory_record',**record))['id']
            assert (await call('memory_record',**record))['id']==i
            assert (await call('memory_search',query='示例控件'))['total']==1
            assert (await call('memory_search',query='未导入样例'))['total']==0
            assert (await call('memory_search',query='个人档案'))['total']==0
            assert 'error' in await call('memory_record',**dict(record,evidence='password=example'))
            assert '待复核键盘操作' in (root/'AGENTS.md').read_text('utf8')
            assert '待复核键盘操作' in snapshot()['brief'] and snapshot()['docs']==2
    asyncio.run(exercise())
    print('record, deduplication, privacy, refresh OK')
