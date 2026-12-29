"""Black-box acceptance using only the installer and documented TRAE hook events."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json, os, subprocess, sys, sqlite3
from contextlib import closing

package=Path(__file__).resolve().parents[1]/'plus/TRAE/memory.pyz'
with TemporaryDirectory() as tmp:
    root=Path(tmp)/"自动整理 示例"
    local=root/'.trae'
    home=local/'memory'
    local.mkdir(parents=True)
    (root/'AGENTS.md').write_text('## 基础规则\n必须保存原始编号，禁止覆盖用户文件。','utf8')
    (root/'README.md').write_text('## 经验\n修复了重复注册问题，原因是重复监听。','utf8')
    custom={'hooks':[{'type':'command','command':'Write-Output test'}]}
    (local/'hooks.json').write_text(json.dumps({'hooks':{'Stop':[custom]}}))
    env=dict(os.environ,APPDATA=tmp,LOCALAPPDATA=tmp)
    def install():
        subprocess.run([sys.executable,'-I','-X','utf8',package,root,'--takeover'],env=env,check=True)
        config=json.loads((local/'hooks.json').read_bytes())['hooks']
        assert len(config['Stop'])==2 and config['Stop'][0]==custom
        assert len(config['UserPromptSubmit'])==1
        assert (home/'index.html').exists()
        assert 'trae_hook.py' in config['Stop'][-1]['hooks'][0]['command']
        assert (home/'capture.version').read_text('ascii') not in config['Stop'][-1]['hooks'][0]['command']
        return config
    def snapshot():
        return json.loads((home/'panel-data.js').read_text('ascii')[11:-2])
    config=install()
    def send(event,cwd=root,sid='session',**extra):
        payload=dict(session_id=sid,cwd=str(cwd),hook_event_name=event,**extra)
        cmd=config[event][-1]['hooks'][0]['command']
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',cmd],
                       cwd=root,input=json.dumps(payload).encode(),env=env,check=True,stdout=subprocess.PIPE)
        return result.stdout.strip()
    send('UserPromptSubmit',cwd=Path(tmp),prompt='不可跨项目')
    send('UserPromptSubmit',prompt='中断的孤立问题')
    reply=json.loads(send('UserPromptSubmit',prompt='请验证自动采集并保留原始编号'))
    assert set(reply)=={'hookSpecificOutput'}
    hook=reply['hookSpecificOutput']
    assert hook['hookEventName']=='UserPromptSubmit'
    brief=(root/'AGENTS.md').read_bytes().decode()
    assert snapshot()['brief']==brief
    for phrase in ('最近提问 #2 请验证自动采集','## 我的待办','## 最近工作动态'):
        assert phrase in brief and phrase in hook['additionalContext']
    assert not send('Stop',last_assistant_message='已完成自动采集验证，原始编号保存成功。\n修改见 [example_module.py](file:///c:/example/%E7%A4%BA%E4%BE%8B/src/packages/sample_app/components/example_module.py#L20-L25)。')
    brief=(root/'AGENTS.md').read_bytes().decode()
    assert '助手答复 #3 已完成自动采集验证' in brief and snapshot()['brief']==brief
    send('Stop',last_assistant_message='重复事件')
    send('UserPromptSubmit',prompt='password=example')
    send('Stop',last_assistant_message='不可关联到上个请求')
    for _ in range(2):
        view=snapshot()
        assert (view['captured'],view['inputs'],view['answers'])==(1,2,1),view['captured']
        cards={g['title']:str(g['lines']) for g in view['groups']}
        assert len(cards)==10
        assert '原始编号' in cards['我今天干了什么']
        assert '重复监听' in cards['经验、教训与纠正']
        assert '禁止覆盖' in cards['重要约束与来源']
        assert '助手答复' in cards['历史对话与关联']
        assert cards['我的待办']=='[]'
        with closing(sqlite3.connect((home/'data.db').as_uri()+'?mode=ro',uri=True)) as c:
            assert c.execute('select count(*) from qa_turns').fetchone()==(1,)
            assert c.execute('SELECT source FROM qa_turns').fetchall()==[(2,)]
            assert c.execute('SELECT source FROM qa_pending').fetchall()==[(1,)]
        assert config==install()
    print('PASS: auto organization, hook pair, privacy, isolation, QA, reinstall')
    context=json.loads(send('UserPromptSubmit',prompt='继续检查上一轮'))['hookSpecificOutput']['additionalContext']
    assert '历史答复 #3 已完成自动采集验证' in context
    assert '最近提问 #4 继续检查上一轮' in context
    print('PASS: immediate AGENTS, panel parity, next prompt handoff')
    send('Stop',last_assistant_message='已继续检查，确认上一轮验证通过。')
    reply=json.loads(send('UserPromptSubmit',sid='sub-session',prompt='新开子代理继续处理刚才的工作'))
    context=reply['hookSpecificOutput']['additionalContext']
    assert '接手前的当前记忆' in context
    assert '最近提问 #4 继续检查上一轮' in context and '助手答复 #5 已继续检查' in context
    brief=(root/'AGENTS.md').read_bytes().decode()
    assert '上一段提问 #4 继续检查上一轮' in brief and '上一轮答复 #5 已继续检查' in brief
    assert '新开子代理继续处理刚才的工作' in brief and snapshot()['brief']==brief
    print('PASS: new session restores previous memory immediately')
