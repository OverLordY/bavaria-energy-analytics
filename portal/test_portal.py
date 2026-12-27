from playwright.sync_api import sync_playwright
from pathlib import Path
import sys
base=sys.argv[1] if len(sys.argv)>1 else Path('portal/site/index.html').resolve().as_uri()
with sync_playwright() as p:
    browser=p.chromium.launch()
    for device in ('Desktop Chrome','Pixel 5'):
        for lang in ('de','en'):
            opts=dict(p.devices[device])
            opts.pop('default_browser_type',None)
            ctx=browser.new_context(**opts)
            assert not ctx.cookies()
            page=ctx.new_page()
            errors=[]
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.set_default_timeout(6000)
            response=page.goto(base+'?lang='+lang)
            assert response.status==200 and page.url.startswith(base)
            assert page.locator('html').get_attribute('lang')==lang
            assert ('Wann' if lang=='de' else 'When') in page.inner_text('h1')
            assert page.evaluate('document.body.scrollWidth <= innerWidth')
            assert page.locator('path').count()==96 and page.locator('.pair').count()==11
            assert 'Forchheim' in page.inner_text('#local')
            page.locator('.pair').last.click()
            assert 'Nov' in page.inner_text('#detail')
            page.select_option('#district','09564')
            page.click('#bat')
            assert 'Nürnberg' in page.inner_text('#local') and 'MWh' in page.inner_text('#local')
            page.select_option('#scenario',index=2)
            assert '697' in page.inner_text('#cost')
            for d,n in [('2025-03-30',23),('2025-10-26',25),('2026-01-15',24)]:
                page.fill('#day',d)
                assert page.locator('.hour').count()==n
            other='en' if lang=='de' else 'de'
            page.click('#'+other)
            assert page.locator('html').get_attribute('lang')==other
            assert not errors,errors
            print('PASS',device,lang,page.viewport_size,response.status,flush=True)
            ctx.close()
    browser.close()
