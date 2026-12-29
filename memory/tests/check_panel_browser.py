"""Open the portable dashboard as a local file without a web server."""
import json, shutil, tempfile, time
from pathlib import Path
from playwright.sync_api import sync_playwright

with tempfile.TemporaryDirectory() as folder, sync_playwright() as api:
    home = Path(folder)
    runtime = home / '示例项目'
    runtime.mkdir()
    page = runtime / 'index.html'
    shutil.copyfile(Path(__file__).resolve().parents[1]/'plus/index.html', page)
    def publish(n, age=0):
        data = dict(project='示例',client='trae',inputs=n,answers=0,notes=1,docs=2,
                    updated=int((time.time()-age)*1000),
                    groups=[dict(id='current',title='当前工作',lines=[f'当前任务{n}']),
                            dict(id='history',title='历史',lines=['历史依据<img src=x>'])])
        (home/'panel-data.js').write_text('showMemory('+json.dumps(data)+');','ascii')
    browser = api.chromium.launch(channel='chrome',headless=True)
    tab = browser.new_page()
    errors = []
    tab.on('pageerror',lambda error: errors.append(str(error)))
    tab.on('console',lambda msg: print(msg.text[:180]) if msg.type=='error' else None)
    tab.set_default_timeout(8000)
    publish(1, 120)
    tab.goto(page.as_uri())
    tab.get_by_text('当前任务1').wait_for()
    assert '历史快照' in tab.locator('#status').inner_text()
    assert not tab.locator('img').count()
    tab.fill('#q','任务')
    publish(2)
    tab.get_by_text('当前任务2').wait_for()
    assert tab.input_value('#q')=='任务' and not tab.locator('#history details').count()
    tab.reload()
    tab.get_by_text('当前任务2').wait_for()
    tab.set_viewport_size(dict(width=375,height=810))
    assert tab.evaluate('document.body.scrollWidth<=innerWidth')
    assert not errors, errors
    browser.close()
    print('file loading, stale state, automatic update, search, text safety and mobile width OK')
