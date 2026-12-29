"""Read-only verification of an installed TRAE connection against the original digest."""
import asyncio,hashlib,json,sys,sqlite3
from pathlib import Path
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters,stdio_client

async def check(root,expected):
    spec=json.loads((root/'.trae/mcp.json').read_bytes())['mcpServers']['persistent-memory']
    async with stdio_client(StdioServerParameters(**spec)) as (read,write), ClientSession(read,write) as client:
        await client.initialize()
        async def call(name,**kw):
            r=await client.call_tool(name,kw)
            assert not r.is_error,name
            return r.structured_content or json.loads(r.content[0].text)
        names={t.name for t in (await client.list_tools()).tools}
        assert 'memory_record' in names
        print(sorted(names))
        page=await call('memory_search',item_id=1)
        text=page['text']
        while page['next_offset'] is not None:
            page=await call('memory_search',item_id=1,offset=page['next_offset'])
            text+=page['text']
        assert hashlib.sha256(text.encode()).hexdigest()==expected
        print('source',len(text.encode()),len(text.splitlines()))
        print('active',(await call('memory_search'))['total'],'all',(await call('memory_search',archive=True))['total'])
        for term in sys.argv[3:]:
            hits=await call('memory_search',query=term)
            assert hits['total'],term
            print(term,hits['total'],[(r['id'],r['line']) for r in hits['items'][:3]])
        assert (await call('memory_home'))['brief']==(root/'AGENTS.md').read_bytes().decode()
        hist=await call('memory_recall',limit=1)
        print('history',hist.get('total'))
        print('integrity',sqlite3.connect(next(root/('.'+h)/'memory/data.db' for h in ('trae','codex','dsh') if (root/('.'+h)/'memory/data.db').exists()).as_uri()+'?mode=ro',uri=True).execute('pragma integrity_check').fetchone())
asyncio.run(check(Path(sys.argv[1]),sys.argv[2]))
