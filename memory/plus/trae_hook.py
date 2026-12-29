"""Persistent entry point for project-scoped TRAE hook events."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile

home=Path(__file__).resolve().parent
root=home.parent.parent
if home!=root/'.trae/memory' or (home/'.project').read_text('utf8')!='trae:'+hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:20]:
    raise SystemExit('项目绑定不匹配')

def diagnostic(code):
    # Keep only operational status, never prompts, paths, traceback or reply content.
    try:
        with tempfile.NamedTemporaryFile(dir=home,delete=False) as out:
            out.write(code.encode('ascii'))
        Path(out.name).replace(home/'capture.status')
    except OSError:
        print('Hook status unavailable',file=sys.stderr)

def main():
    version=(home/'capture.version').read_text('ascii').strip()
    if not re.fullmatch('[a-f0-9]{16}',version):raise ValueError('version')
    script=home/version/'external.py'
    if script.resolve()!=script:raise ValueError('path')
    event=json.loads(sys.stdin.buffer.read())
    if not isinstance(event,dict):raise ValueError('event')
    if event.get('hook_event_name') not in ('UserPromptSubmit','Stop'):return
    if not event.get('session_id'):return diagnostic('no_session')
    cwd=event.get('cwd') or os.environ.get('TRAE_PROJECT_DIR')
    if not cwd or Path(cwd).resolve()!=root:return diagnostic('other_root')
    if any(Path(r).resolve()!=root for r in (event.get('workspace_roots') or [])):
        return diagnostic('multi_root')
    event['cwd']=str(root)
    sys.argv=[str(script),'trae',str(root),'--capture']
    try:
        runpy.run_path(str(script),init_globals={'hook_event':event},run_name='__main__')
    except SystemExit as e:
        if e.code not in (0,None):raise
    diagnostic('ok')

try:
    main()
except Exception as exc:
    diagnostic('error_'+type(exc).__name__)
    print('TRAE memory hook failed: '+type(exc).__name__,file=sys.stderr)
    raise SystemExit(1)
