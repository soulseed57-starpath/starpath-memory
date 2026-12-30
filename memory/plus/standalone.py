"""Project-local installer. Legacy per-user stores are read only for migration."""
import hashlib,json,os,sys,sqlite3,subprocess,tempfile,shutil,tomllib
from pathlib import Path
from zipfile import ZipFile
from contextlib import closing
if sys.version_info[:2]!=(3,12):raise SystemExit('需要 Windows Python 3.12')
archive=Path(sys.argv[0]).resolve()
project=Path(sys.argv[1] if len(sys.argv)>1 else '.').resolve()
if '--profile' in sys.argv:raise SystemExit('只支持从项目原始资料自动整理')
if not project.is_dir():raise SystemExit('请选择已有的工作目录')
with ZipFile(archive) as z:
    client=z.read('client').decode()
    name='persistent-memory'
    parent={'codex':Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex'),'dsh':Path(os.environ.get('DSH_HOME') or Path.home()/'.dsh'),'trae':Path(os.environ['LOCALAPPDATA'])/'Trae'}[client]
    key=hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:20]
    legacy=parent/name/key
    local=project/('.'+client)
    home=local/'memory'
    db=home/'data.db'
    for entry in (home,db,home/'data',home/'data/turns.jsonl',home/'brief.sha256',local/'config.toml',local/'profiles',home/'start.cmd'):
        if entry.resolve()!=entry:raise SystemExit('拒绝链接路径 '+str(entry))
    if db.exists() and not (home/'.project').is_file():
        raise SystemExit('目标已有未标识的数据库，保留原文件。')
    binding=home/'.project'
    if binding.resolve()!=binding or (binding.exists() and binding.read_text('utf8')!=client+':'+key):
        raise SystemExit('项目目录与数据库不匹配')
    home.mkdir(parents=True,exist_ok=True)
    ignore=home/'.gitignore'
    if not ignore.exists():
        with ignore.open('x',encoding='ascii') as stream:stream.write('*\n')
    runtime=home/hashlib.sha256(archive.read_bytes()).hexdigest()[:16]
    if runtime.resolve()!=runtime:raise SystemExit('拒绝链接运行目录')
    if not runtime.exists():
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            working=Path(tmp)/'runtime'
            z.extractall(working)
            working.rename(runtime)
    if not binding.exists():binding.write_text(client+':'+key,encoding='utf8')
    reuse=False
    for peer in ('trae','codex','dsh'):
        if peer==client:continue
        other=project/('.'+peer)/'memory'
        tag=other/'.project'
        if not tag.is_file():continue
        if other.resolve()!=other or tag.resolve()!=tag or tag.read_text('utf8')!=peer+':'+key:
            raise SystemExit('另一宿主的项目绑定不匹配')
        if (other/'data.db').is_file():reuse=True
    if not db.exists() and not reuse:
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            seed=Path(tmp)/'data.db'
            previous_db=legacy/'data.db'
            if previous_db.is_file():
                with closing(sqlite3.connect(previous_db.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(seed)) as dest:
                    src.backup(dest)
                    if dest.execute('pragma integrity_check').fetchone()!=('ok',):raise SystemExit('旧库校验失败')
                    if any(Path(row[0]).resolve()!=project for row in dest.execute('select distinct project from sessions where local=1')):
                        raise SystemExit('旧库包含其他项目')
                # turns.jsonl is rebuilt from the database on first sync.
                receipt=legacy/'brief.sha256'
                if receipt.is_file() and not (home/receipt.name).exists():shutil.copyfile(receipt,home/receipt.name)
            else:seed.write_bytes(z.read('empty.db'))
            seed.rename(db)
cmd=str(Path(sys._base_executable))
args=['-I','-X','utf8',str(runtime/'external.py'),client,str(project)]
def owned(server):
    a=server.get('args',[])
    return (len(a)==6 and a[:3]==args[:3] and a[4:]==args[4:] and
            Path(a[3]).name=='external.py' and Path(a[3]).resolve().parent.parent in (home,legacy))
spec=dict(command=cmd,args=args)
def publish_file(file,before,after):
    if file.resolve()!=file:raise ValueError('拒绝链接路径')
    if before==after:return
    with tempfile.NamedTemporaryFile(dir=file.parent,delete=False) as stream:
        tmp=Path(stream.name)
        stream.write(after)
    try:
        if (file.read_bytes() if file.exists() else None)!=before:raise RuntimeError('文件已变化')
        tmp.replace(file)
    finally:tmp.unlink(missing_ok=True)

def prepare_hooks(remove=False):
    path=local/'hooks.json'
    if path.resolve()!=path:raise ValueError('拒绝链接配置')
    before=path.read_bytes() if path.exists() else None
    config=json.loads(before.decode('utf-8-sig')) if before is not None else {'version':1}
    if config.get('version',1)!=1:raise ValueError('未知 Hook 格式')
    hooks=config.setdefault('hooks',{})
    def quote(value):return "'"+value.replace("'","''")+"'"
    legacy_command='& '+' '.join(map(quote,[cmd,*args,'--capture']))
    command='& '+' '.join(map(quote,[cmd,*args[:3],str(home/'trae_hook.py')]))
    for event in ('UserPromptSubmit','Stop'):
        groups=hooks.get(event,[])
        keep=[]
        for group in groups:
            # Replace only our exact command, including on a version change.
            entries=group.get('hooks',[])
            old_cmd=entries[0].get('command','') if len(entries)==1 else ''
            owned_cmd=old_cmd==command
            if old_cmd and not owned_cmd:
                for previous in home.glob('*/external.py'):
                    if previous.parent.resolve()!=previous.parent:continue
                    if old_cmd==legacy_command.replace(quote(args[3]),quote(str(previous))):
                        owned_cmd=True
                        break
            if not owned_cmd:keep.append(group)
        if not remove:keep.append({'hooks':[{'type':'command','command':command,'timeout':30}]})
        if keep:hooks[event]=keep
        else:hooks.pop(event,None)
    return path,before,json.dumps(config,ensure_ascii=False,indent=2).encode()

if client=='codex':
    f=project/'.codex/config.toml'
    old=f.read_bytes() if f.exists() else b''
    data=tomllib.loads(old.decode('utf-8-sig'))
    existing=data.get('mcp_servers',{}).get(name)
    if existing is not None and existing!=spec:
        if not owned(existing):raise SystemExit('同名连接已存在，保留原配置。')
        # Only rewrite the generated argument line. Keep other TOML sections and comments.
        before=('args = '+json.dumps(existing['args'])).encode()
        if old.count(before)!=1:raise SystemExit('连接已手动编辑，保留原配置。')
        out=old.replace(before,('args = '+json.dumps(args)).encode())
        if tomllib.loads(out.decode('utf-8-sig'))['mcp_servers'][name]['args']!=args:raise SystemExit('配置校验失败')
    elif existing is not None:out=old
    if existing is None:
        out=old+('\n[mcp_servers.'+name+']\ncommand = '+json.dumps(cmd)+'\nargs = '+json.dumps(args)+'\n').encode()
        tomllib.loads(out.decode('utf-8-sig'))
elif client=='trae':
    f=project/'.trae/mcp.json'
    if f.resolve()!=f:raise SystemExit('拒绝链接配置')
    old=f.read_bytes() if f.exists() else b''
    data=json.loads(old or b'{}')
    servers=data.setdefault('mcpServers',{})
    previous=servers.get(name)
    if previous and previous!=spec:
        if not owned(previous):
            raise SystemExit('同名连接已存在，保留原配置。')
    servers[name]={**(previous or {}),**spec}
    hook_file,hook_old,hook_new=prepare_hooks('--restore' in sys.argv)
    if '--restore' in sys.argv:
        subprocess.run([cmd,*args,'--restore'],check=True)
        if hook_old is not None:publish_file(hook_file,hook_old,hook_new)
        raise SystemExit()
    entry=home/'trae_hook.py'
    version=home/'capture.version'
    if any(f.resolve()!=f for f in (entry,version)):raise ValueError('拒绝链接入口')
    old_entry=entry.read_bytes() if entry.exists() else None
    if old_entry is not None and not old_entry.startswith(b'"""Persistent entry point for project-scoped TRAE hook events.'):
        raise SystemExit('同名 Hook 入口已存在，保留原文件。')
    result=subprocess.run([cmd,*args,'--import',*sys.argv[2:]])
    if result.returncode:raise SystemExit(result.returncode)
    publish_file(entry,old_entry,(runtime/'trae_hook.py').read_bytes())
    publish_file(version,version.read_bytes() if version.exists() else None,runtime.name.encode('ascii'))
    out=json.dumps(data,ensure_ascii=False,indent=2).encode()
else:
    profile=name+'-'+key
    f=local/'profiles'/profile/'cordis.patch.yml'
    if f.resolve()!=f:raise SystemExit('拒绝链接配置')
    old=f.read_bytes() if f.exists() else b''
    out=json.dumps([dict(id='mcp-manager',config=dict(servers={name:dict(**spec,enabled=True,transport='stdio',cwd=str(runtime))}))],indent=2).encode()
    if old and old!=out:
        patch=json.loads(old)
        servers=next(item['config']['servers'] for item in patch if item.get('id')=='mcp-manager')
        if not owned(servers.get(name,{})):raise SystemExit('同名配置已存在，保留原设置。')
        servers[name].update(spec,cwd=str(runtime))
        out=json.dumps(patch,indent=2).encode()
    cli=shutil.which('dsh')
    if not (f.parent/'package.json').exists() and cli:
        with tempfile.TemporaryDirectory() as tmp:
            env=dict(os.environ,DSH_HOME=tmp)
            subprocess.run([cli,profile,'--from-default-profile','web','--dump-config'],env=env,stdout=subprocess.DEVNULL,check=True)
            folder=Path(tmp)/'profiles'/profile
            (folder/f.name).write_bytes(out)
            check=subprocess.run([cli,profile,'--dump-config'],env=env,capture_output=True,check=True)
            if b'persistent-memory:' not in check.stdout:raise RuntimeError('服务未加载')
            for file in folder.iterdir():
                if file.name==f.name or (f.parent/file.name).exists():continue
                f.parent.mkdir(parents=True,exist_ok=True)
                if file.is_dir():shutil.copytree(file,f.parent/file.name)
                else:shutil.copyfile(file,f.parent/file.name)
    if not cli:print('已生成 DSH 项目配置。启动时需要可用的 dsh 命令。')
    launcher='@echo off\nsetlocal\ncd /d "%~dp0..\\.."\nset "MEMORY_DSH_SOURCE=%DSH_HOME%"\nset "DSH_HOME=%CD%\\.dsh"\nif exist "%~dp0cli\\node_modules\\.bin\\dsh.cmd" set "PATH=%~dp0cli\\node_modules\\.bin;%PATH%"\nif exist "%DSH_HOME%\\profiles\\'+profile+'\\package.json" (\n  call dsh '+profile+'\n) else (\n  call dsh web --patch "%DSH_HOME%\\profiles\\'+profile+'\\cordis.patch.yml"\n)\n'
    (home/'start.cmd').write_text(launcher,encoding='ascii')
    print(home/'start.cmd')
if client!='trae':
    result=subprocess.run([cmd,*args,'--import'])
    if result.returncode:raise SystemExit(result.returncode)
if old!=out:
    f.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=f.parent,delete=False) as t:t.write(out)
    if (f.read_bytes() if f.exists() else b'')!=old:raise RuntimeError('配置发生变化')
    Path(t.name).replace(f)
if client=='trae':publish_file(hook_file,hook_old,hook_new)
active=home/'runtime.version'
publish_file(active,active.read_bytes() if active.is_file() else None,runtime.name.encode('ascii'))
# Keep a stable entry and upgrade unmodified dashboards from earlier packages.
page=(runtime/'index.html').read_bytes()
stable=home/'index.html'
known={'3643181ab63d0bc6eeff9240c4ccaa00014afc90925c5e964b2e2402f4e3e218',
       '0e8b86b31e9d46d5c564ac3da9eeac1ce292e8b507921c8327849e2bcccf01f4'}
for entry in [stable,*home.glob('*/index.html')]:
    if entry.resolve()!=entry or entry.parent==runtime:continue
    if entry!=stable and not (entry.parent/'external.py').is_file():continue
    prior=entry.read_bytes() if entry.exists() else None
    if prior is None or hashlib.sha256(prior).hexdigest() in known or prior.startswith(b'<!doctype html><!-- persistent-memory:panel -->'):
        publish_file(entry,prior,page)
print('星途·永续记忆插件已安装',client)
print('项目面板',stable if stable.read_bytes()==page else runtime/'index.html')
