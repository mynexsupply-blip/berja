"""Optional Playwright end-to-end test. Run only against a new disposable DB."""
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
if os.getenv('BERJA_TEST_DB')!='1':
    raise SystemExit("Use a new disposable PostgreSQL DB and BERJA_TEST_DB=1.")
import uvicorn
from playwright.sync_api import sync_playwright
from berja.main import app
from berja.worker import run_once
from berja.migrate import migrate

os.environ['ADMIN_USER']='admin'
os.environ['ADMIN_PASSWORD']='synthetic-browser-test-password-only'

migrate()
server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=18347,log_level='error'))
threading.Thread(target=server.run,daemon=True).start()
for i in range(50):
    if server.started: break
    time.sleep(.1)
assert server.started
with sync_playwright() as p:
    browser=p.chromium.launch(**({'executable_path':os.environ['BERJA_CHROMIUM']} if os.getenv('BERJA_CHROMIUM') else {}),args=['--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--single-process','--no-zygote'])
    page=browser.new_page(http_credentials={'username':'admin','password':os.environ['ADMIN_PASSWORD']},viewport={'width':1440,'height':900})
    page.set_default_timeout(6000)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    try:
        page.goto('http://127.0.0.1:18347/')
        page.get_by_role('heading',name='Обзор каталога').wait_for()
        page.get_by_role('link',name='Поставщики').click()
        page.get_by_role('heading',name='Поставщики').wait_for()
        page.get_by_role('button',name='+ Добавить').click()
        page.get_by_label('Название',exact=True).fill('Demo Test')
        page.get_by_role('button',name='Сохранить').click()
        page.get_by_text('Demo Test',exact=True).wait_for()
        page.get_by_role('link',name='Каталоги / импорт').click()
        page.get_by_role('button',name='+ Excel / PDF').click()
        page.locator('[name=supplier_id]').fill('1')
        page.locator('[name=name]').fill('Demo catalog')
        page.locator('[name=file]').set_input_files({'name':'demo.csv','mimeType':'text/csv','buffer':b'Name;SKU\nDemo hammer;X001\n'})
        page.get_by_role('button',name='Загрузить',exact=True).click()
        page.get_by_text('Demo catalog',exact=True).first.wait_for()
        assert run_once()
        page.get_by_role('button',name='Обновить').click()
        page.get_by_role('button',name='Проверить',exact=True).click()
        page.get_by_role('button',name='Проверить / утвердить').click()
        page.locator('[name=category_id]').fill('1')
        page.get_by_role('button',name='Утвердить',exact=True).click()
        page.get_by_text('В этой группе нет кандидатов.').wait_for()
        page.get_by_role('link',name='Товары').click()
        page.get_by_text('Demo hammer',exact=True).wait_for()
        assert not errors,errors
        if os.getenv('BERJA_SCREENSHOT'): page.screenshot(path=os.environ['BERJA_SCREENSHOT'])
        print('BROWSER PASS: dashboard, supplier, CSV upload, worker, review, product list')
    except Exception:
        print('Browser form error:',page.locator('#formError').inner_text())
        raise
    finally:
        browser.close()
