#!/usr/bin/env python3
"""Parent-owned real-browser admission; never imported/launched by focused pytest.

Requires an already served demo and installed Python Playwright on Aegis.
No browser download/default executable path, fixture/role discovery, or deployment.
"""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

CHROMIUM = ['/usr/bin/google-chrome', '/home/agent/.cache/ms-playwright/chromium-1228/chrome-linux64/chrome']
BEATS = [0, 8000, 20000, 30000, 38000, 50000]


def frame_query(url):
    return parse_qs(urlsplit(url).query)


async def run(args):
    from playwright.async_api import async_playwright, expect
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    failures, completed, screenshots, not_exercised = [], [], [], []
    executable = args.chromium or next((p for p in CHROMIUM if Path(p).is_file()), None)
    if not executable or not Path(executable).is_file():
        raise RuntimeError('Pass an installed Chromium executable with --chromium.')
    base = args.url.rstrip('/')
    origin = urlsplit(base)
    if origin.scheme not in ('http', 'https') or not origin.netloc or origin.username or origin.password:
        raise RuntimeError('Expected a served HTTP(S) URL without credentials.')

    async def check(name, fn):
        try:
            await fn()
            completed.append(name)
        except Exception as exc:
            failures.append({'check': name, 'error': str(exc)[:2000]})

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=executable, headless=True)
        context = await browser.new_context(viewport={'width':1440,'height':1000})
        page = await context.new_page()
        page.set_default_timeout(15000)
        console_errors, bad_resources, private_requests = [], [], []
        expected_failure_mode = False

        def observe_request(request):
            u = urlsplit(request.url)
            permitted = {'/', '/index.html','/player.js','/style.css','/api/meta','/api/frame',
                         '/media/00-round-table.mp4','/media/00-round-table.jpg',
                         '/media/01-turret.mp4','/media/01-turret.jpg',
                         '/media/02-breakfast.mp4','/media/02-breakfast.jpg'}
            if u.scheme not in ('data','blob') and (u.netloc != origin.netloc or u.path not in permitted):
                private_requests.append(request.url)

        page.on('request', observe_request)
        page.on('pageerror', lambda e: console_errors.append(str(e)))
        page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' and not expected_failure_mode else None)
        page.on('response', lambda r: bad_resources.append(f'{r.status} {r.url}') if r.status >= 400 and not expected_failure_mode else None)
        page.on('requestfailed', lambda r: bad_resources.append(f'{r.failure} {r.url}') if not expected_failure_mode and 'ERR_ABORTED' not in (r.failure or '') else None)

        async def load():
            async with page.expect_response(lambda r: '/api/frame?' in r.url and frame_query(r.url).get('time_ms') == ['0']) as response:
                await page.goto(base + '/', wait_until='load')
            assert (await response.value).status == 200
            await expect(page.locator('#seats .seat')).not_to_have_count(0)

        async def current(pov, time, action):
            async with page.expect_response(lambda r: urlsplit(r.url).path == '/api/frame' and frame_query(r.url).get('pov') == [pov] and frame_query(r.url).get('time_ms') == [str(time)]) as response:
                await action()
            r = await response.value
            assert r.status == 200, f'Frame rejected: {r.status}'
            frame = await r.json()
            scene_players = [] if frame['scene'] == 'turret' else sorted(frame['players'], key=lambda p:p['seat'])
            await expect(page.locator('#seats .seat')).to_have_count(len(scene_players))
            await expect(page.locator('#beat-title')).to_have_text(frame['title'])
            if frame['scene'] == 'turret':
                await expect(page.locator('#seats .seat:visible, #seats .name:visible, #seats .portrait:visible')).to_have_count(0)
                await expect(page.locator('#table-diagram')).to_be_hidden()
                await expect(page.locator('#scene-caption')).to_have_text('Attendance and dialogue not recorded')
                await expect(page.locator('#scene-title')).to_have_text('Attendance and dialogue not recorded')
            else:
                await expect(page.locator('#table-diagram')).to_be_visible()
                await expect(page.locator('#scene-caption')).to_have_text('State map — not room attendance')
            # Compare state-map DOM to the actual response, never claim attendance.
            await expect(page.locator('#seats .role')).to_have_text([p['role'] or 'Role hidden' for p in scene_players])
            for index, player in enumerate(scene_players):
                await expect(page.locator('#seats .seat').nth(index)).to_have_attribute('data-status', player['status'])
            if frame['target_id']:
                name = next(p['name'] for p in frame['players'] if p['id'] == frame['target_id'])
                await expect(page.locator('#outcome')).to_contain_text('Recorded selection: '+name)
            else:
                await expect(page.locator('#outcome')).to_have_text('No selection disclosed in this frame.')
            return frame

        async def seek(time):
            # Native range interaction: mouse near target, native keys for exact ms.
            # No controller hooks, JS value injection or timer sleeps.
            scrub = page.locator('#scrub')
            await scrub.scroll_into_view_if_needed()
            box = await scrub.bounding_box()
            assert box is not None, 'Range has no native input bounding box'
            async def move():
                await scrub.focus()
                if time in (0,65000):
                    await scrub.press('Home' if time == 0 else 'End')
                else:
                    # Chromium range thumb is ~16px; correct residual using keys.
                    await page.mouse.click(box['x']+8+(box['width']-16)*time/65000, box['y']+box['height']/2)
                    actual = int(await scrub.input_value())
                    key = 'ArrowRight' if actual < time else 'ArrowLeft'
                    for _ in range(abs(time-actual)):
                        await scrub.press(key)
                assert int(await scrub.input_value()) == time
                # A seek to unchanged value emits no input; use a native one-ms
                # detour to ensure an authoritative response is requested.
                if time == int(await scrub.input_value()):
                    await scrub.press('ArrowLeft' if time else 'ArrowRight')
                    await scrub.press('ArrowRight' if time else 'ArrowLeft')
            return await current(await page.locator('#pov').input_value(), time, move)

        async def lens(pov):
            time = int(await page.locator('#scrub').input_value())
            return await current(pov, time, lambda: page.locator('#pov').select_option(pov))

        async def screenshot(name):
            path = output/(name+'.png')
            await page.screenshot(path=str(path), full_page=True)
            screenshots.append(str(path))
            assert await page.evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth+1'), 'Overflow: '+name

        async def shape():
            await load()
            assert await page.locator('#pov').input_value() == 'faithful'
            for id_ in ['pov','viewer','play','restart','previous','next','scrub']:
                await expect(page.locator('#'+id_)).to_be_enabled()
            await expect(page.locator('#beats button')).to_have_count(6)
            meta_response = await context.request.get(base+'/api/meta')
            meta = await meta_response.json()
            assert set(meta) == {'title','session_id','duration_ms','fixture_label','players','beats','media'}
            assert all(set(p) == {'id','name'} for p in meta['players'])
            assert meta['duration_ms'] == 65000
            for slot in meta['media']:
                for key in ['url','poster_url']:
                    r = await context.request.get(base+slot[key])
                    assert r.ok, f'Media unavailable: {slot[key]}'
            if meta['media']:
                await page.wait_for_function("document.querySelector('#atmosphere').readyState>=2 && document.querySelector('#poster').naturalWidth>0")
            await expect(page.locator('#seats .role')).to_have_text(['Role hidden']*len(meta['players']))

        async def transport():
            await page.locator('#restart').click()
            await expect(page.locator('#scrub')).to_have_value('0')
            await current('faithful',8000,lambda:page.locator('#next').click())
            await current('faithful',0,lambda:page.locator('#previous').click())
            await page.locator('#play').click()
            await expect(page.locator('#play')).to_have_text('Pause')
            await page.wait_for_function("Number(document.querySelector('#scrub').value)>0")
            await page.locator('#play').click()
            await expect(page.locator('#play')).to_have_text('Play')
            await page.locator('h1').click()
            await page.keyboard.press('Space')
            await expect(page.locator('#play')).to_have_text('Pause')
            await page.keyboard.press('Space')
            await expect(page.locator('#play')).to_have_text('Play')
            await page.locator('#scrub').focus()
            before = int(await page.locator('#scrub').input_value())
            await page.keyboard.press('ArrowRight')
            assert int(await page.locator('#scrub').input_value()) == before+1
            await page.keyboard.press('Tab')
            assert await page.evaluate('document.activeElement.tagName') == 'BUTTON'

        async def thresholds():
            for t in [19999,20000,29999,30000,33999,34000,44999,45000,53999,54000,57999,58000,61999,62000,65000]:
                frame = await seek(t)
                if t < 62000:
                    assert all(p['status'] != 'murdered' for p in frame['players'])
                if 38000 <= t < 62000:
                    assert frame['target_id'] is None
                if t == 61999:
                    assert len(frame['unresolved']) >= 2
                if t == 62000:
                    assert frame['unresolved'] == [frame['target_id']]
                    assert sum(p['status']=='murdered' for p in frame['players']) == 1
                if t < 20000:
                    assert frame['tally'] is None
                elif t == 20000:
                    assert frame['tally'] and frame['ballots']
                if t == 29999:
                    assert not any(p['status']=='banished' for p in frame['players'])
                if t == 30000:
                    assert any(p['status']=='banished' for p in frame['players'])
                if t == 33999:
                    assert all(p['role'] is None for p in frame['players'])
                if t == 34000:
                    assert any(p['status']=='banished' and p['role'] for p in frame['players'])
            for t in BEATS:
                await seek(t)
                await screenshot('desktop-beat-'+str(t))

        async def role_clear():
            await seek(0)
            await page.locator('.provenance summary').click()
            f = await lens('omniscient')
            assert any(p['role']=='traitor' for p in f['players'])
            await lens('faithful')
            assert 'traitor' not in (await page.locator('#seats').inner_text()).lower()
            assert 'traitor' not in (await page.locator('#sources').inner_text()).lower()
            await lens('omniscient')
            assert (await seek(44999))['target_id'] is None
            assert (await seek(45000))['target_id'] is not None
            await lens('faithful')

        async def rejection():
            nonlocal expected_failure_mode
            expected_failure_mode = True
            try:
                r = await context.request.get(base+'/api/frame?pov=traitor&time_ms=0&viewer_id=UNKNOWN_TRAIT')
                assert r.status in (400,403)
                assert 'UNKNOWN_TRAIT' not in await r.text()
                await seek(0)
                await page.locator('#viewer').select_option('')
                async with page.expect_response(lambda r: '/api/frame?' in r.url and frame_query(r.url).get('pov') == ['traitor']):
                    await page.locator('#pov').select_option('traitor')
                await expect(page.locator('#error')).to_contain_text('unavailable')
                await expect(page.locator('#seats .seat')).to_have_count(0)
                await expect(page.locator('#play')).to_have_text('Play')
                await lens('faithful')
                if args.traitor_viewer:
                    await current('faithful',0,lambda:page.locator('#viewer').select_option(args.traitor_viewer))
                    f = await lens('traitor')
                    assert any(p['id']==args.traitor_viewer and p['role']=='traitor' for p in f['players'])
                    await seek(38000)
                    await seek(45000)
                    await seek(50000)  # deterministic state map restored
                    await seek(0)
                    await lens('faithful')
                    await current('faithful',0,lambda:page.locator('#viewer').select_option(''))
            finally:
                expected_failure_mode = False

        async def server_error():
            nonlocal expected_failure_mode
            expected_failure_mode = True
            async def error_route(route):
                await route.fulfill(status=503, content_type='application/json', body='{"code":"unavailable","message":"Presentation is temporarily unavailable."}')
            try:
                await page.route('**/api/frame?*', error_route)
                await page.locator('#play').click()
                await expect(page.locator('#error')).to_contain_text('Playback paused')
                await expect(page.locator('#seats .seat')).to_have_count(0)
                await expect(page.locator('#sources li')).to_have_count(0)
                await expect(page.locator('#table-diagram')).to_be_hidden()
                await expect(page.locator('#scene-caption')).to_have_text('No current state map')
                await expect(page.locator('#play')).to_have_text('Play')
            finally:
                await page.unroute('**/api/frame?*', error_route)
                expected_failure_mode = False
            await current('faithful',int(await page.locator('#scrub').input_value()),lambda:page.locator('#retry').click())

        async def race():
            # Isolated race fault injection deliberately ignores abort for the
            # real omniscient fetch, testing the production generation guard.
            ctx = await browser.new_context(viewport={'width':1440,'height':1000})
            await ctx.add_init_script("""const originalFetch=window.fetch;window.fetch=(url,options={})=>originalFetch(url,String(url).includes('pov=omniscient')?{...options,signal:undefined}:options);""")
            p = await ctx.new_page()
            arrived, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
            p.on('pageerror', lambda e:console_errors.append(str(e)))
            async def delay(route):
                if frame_query(route.request.url).get('pov') != ['omniscient']:
                    await route.continue_(); return
                response = await route.fetch()
                arrived.set()
                await release.wait()
                await route.fulfill(response=response)
                delivered.set()
            try:
                await p.route('**/api/frame?*', delay)
                await p.goto(base+'/',wait_until='load')
                await expect(p.locator('#seats .seat')).not_to_have_count(0)
                await p.locator('#pov').select_option('omniscient')
                await asyncio.wait_for(arrived.wait(),15)
                await expect(p.locator('#seats .seat')).to_have_count(0)
                await expect(p.locator('#table-diagram')).to_be_hidden()
                await expect(p.locator('#scene-caption')).to_have_text('No current state map')
                await p.locator('#pov').select_option('faithful')
                await expect(p.locator('#seats .seat')).not_to_have_count(0)
                async with p.expect_response(lambda r: frame_query(r.url).get('pov') == ['omniscient']):
                    release.set()
                await asyncio.wait_for(delivered.wait(),15)
                # Flush promise/render turns via native animation frames, not a sleep.
                await p.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
                roles = await p.locator('#seats .role').all_text_contents()
                assert roles and all(r=='Role hidden' for r in roles)
            finally:
                release.set()
                await ctx.close()

        async def media_failure_and_reduced():
            ctx = await browser.new_context(reduced_motion='reduce',viewport={'width':1440,'height':1000})
            p = await ctx.new_page()
            p.on('pageerror', lambda e:console_errors.append(str(e)))
            try:
                await p.goto(base+'/',wait_until='load')
                await expect(p.locator('#seats .seat')).not_to_have_count(0)
                meta = await (await ctx.request.get(base+'/api/meta')).json()
                if meta['media']:
                    await expect(p.locator('#media-status')).to_contain_text('Reduced motion')
                    assert await p.locator('#atmosphere').evaluate('(v)=>v.paused && !v.getAttribute("src")')
                    await expect(p.locator('#poster')).to_be_visible()
                    await p.emulate_media(reduced_motion='no-preference')
                    await p.route('**/media/*.mp4', lambda route:route.abort('failed'))
                    await p.reload(wait_until='load')
                    await expect(p.locator('#media-status')).to_contain_text('unavailable')
                    await expect(p.locator('#seats .seat')).not_to_have_count(0)
                    await expect(p.locator('#atmosphere')).to_be_hidden()
                else:
                    not_exercised.append('Video failure/static AI poster: served demo has no media; deterministic no-media path checked instead.')
                    await expect(p.locator('#media-status')).to_contain_text('Deterministic scene')
            finally:
                await ctx.close()

        async def layouts():
            await seek(62000)
            for width,height in [(1440,1000),(390,844),(320,740),(844,390)]:
                await page.set_viewport_size({'width':width,'height':height})
                await page.evaluate('()=>new Promise(requestAnimationFrame)')
                assert await page.evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth+1'), f'Overflow at {width}x{height}'
                for id_ in ['pov','viewer','play','restart','previous','next']:
                    box = await page.locator('#'+id_).bounding_box()
                    assert box is not None, f'Missing control: {id_}'
                    assert box['height'] >= 44, f'Touch height: {id_} at {width}'
                await screenshot(f'viewport-{width}x{height}')

        async def resources():
            assert not private_requests, 'Unexpected/private requests: '+repr(private_requests)
            assert not console_errors, 'Console errors: '+repr(console_errors)
            assert not bad_resources, 'Resource failures: '+repr(bad_resources)

        for name, fn in [('served-shape/default/controls',shape), ('native-transport/keyboard',transport),
                         ('exact-reveals/screenshots',thresholds), ('explicit-lenses/clearing',role_clear),
                         ('safe-viewer-rejection',rejection), ('server-error/pause/clear',server_error),
                         ('delayed-omniscient-race',race), ('media-failure/reduced-motion',media_failure_and_reduced),
                         ('desktop/mobile/landscape-fit',layouts), ('console/network/resources',resources)]:
            await check(name, fn)
        await browser.close()
    result = {'url':base, 'chromium':executable, 'completed_checks':completed, 'failures':failures, 'not_exercised':not_exercised, 'screenshots':screenshots}
    (output/'acceptance.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',required=True)
    parser.add_argument('--output-dir',required=True)
    parser.add_argument('--chromium')
    parser.add_argument('--traitor-viewer',help='Known local fixture ID supplied by parent, not discovered from API')
    args = parser.parse_args()
    try:
        return asyncio.run(run(args))
    except Exception as exc:
        result = {'failures':[{'check':'runner-startup','error':str(exc)[:2000]}]}
        path = Path(args.output_dir); path.mkdir(parents=True,exist_ok=True)
        (path/'acceptance.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
