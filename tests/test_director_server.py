"""Offline integration admission. TestClient/ASGI only: never binds a socket."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from traitorsim.director.compiler import _compile_records
from traitorsim.director.models import InputEvent
from traitorsim.director.projection import project_frame

FIXTURE = Path(__file__).parent / 'fixtures/director/synthetic.jsonl'


def raw():
    return [json.loads(x) for x in FIXTURE.read_text().splitlines()]


def compile_data(data):
    return _compile_records([InputEvent.model_validate(x) for x in data], 'demo')


def world(n, victim):
    """n pre-murder candidates; unknown initial roles permit every candidate world."""
    data = raw()
    ids = [f'p{i}' for i in range(n)] + ['ban']
    data[0]['payload'] = {'players': [{'id': p, 'name': p} for p in ids]}
    data[1]['payload'] = {'votes': {p: ('p0' if p == 'ban' else 'ban') for p in ids},
                           'vote_counts': {'ban': n, 'p0': 1}}
    data[2]['payload'] = {'player_id': 'ban'}
    data[3]['payload'] = {'player_id': victim}
    return data


@pytest.mark.parametrize('n', [2, 3, 4, 5, 6, 22, 64])
def test_grouped_breakfast_every_candidate(n):
    ids = [f'p{i}' for i in range(n)]
    worlds = {v: compile_data(world(n, v)) for v in ids}
    for time in [50000, 53999, 54000, 57999, 58000, 61999]:
        serialized = {}
        for victim, artifact in worlds.items():
            frame = project_frame(artifact, 'faithful', time)
            pending = ids[:]
            for _ in range(sum(time >= t for t in (54000, 58000))):
                mid = len(pending) // 2
                if mid >= 2 and len(pending) - mid >= 2:
                    left, right = pending[:mid], pending[mid:]
                    pending = left if victim in left else right
            assert frame.breakfast.pending_ids == pending
            assert len(pending) >= 2 and victim in pending
            assert frame.breakfast.arrived_ids == [p for p in ids if p not in pending]
            assert frame.murder is None
            assert not any(p.state == 'murdered' for p in frame.players)
            text = frame.model_dump_json()
            key = tuple(pending)
            assert serialized.setdefault(key, text) == text
        if time < 54000:
            assert len(serialized) == 1
    for victim, artifact in worlds.items():
        frame = project_frame(artifact, 'faithful', 62000)
        assert frame.breakfast.pending_ids == [victim]
        assert frame.breakfast.arrived_ids == [p for p in ids if p != victim]
        assert frame.murder.player_id == victim
        assert project_frame(artifact, 'faithful', 65000).breakfast.pending_ids == []


def client(tmp_path, data=None, **kwargs):
    from traitorsim.director.server import create_app
    path = tmp_path / 'events.jsonl'
    path.write_text(''.join(json.dumps(e) + '\n' for e in (raw() if data is None else data)))
    return TestClient(create_app(path, 'demo', allowed_hosts=['testserver'], **kwargs))


@pytest.mark.parametrize('time', [0, 8000, 20000, 30000, 38000, 50000, 34000, 44999, 45000, 54000, 58000, 61999, 62000, 65000])
@pytest.mark.parametrize('pov,viewer', [('faithful', None), ('traitor', 'a'), ('omniscient', None)])
def test_adapter_projection(tmp_path, time, pov, viewer):
    c = client(tmp_path)
    query = {'pov': pov, 'time_ms': str(time)}
    if viewer:
        query['viewer_id'] = viewer
    response = c.get('/api/frame', params=query)
    assert response.status_code == 200
    f = response.json()
    p = project_frame(compile_data(raw()), pov, time, viewer)
    assert set(f) == {'time_ms','duration_ms','pov','scene','beat','title','message','players','tally','ballots','target_id','revealed_role','arrivals','unresolved','gaps','notes','source_event_ids'}
    assert f['pov'] == pov and f['time_ms'] == time and f['duration_ms'] == 65000
    assert f['beat']['id'] == p.phase
    assert f['scene'] == {'round_table':'round-table','traitors_turret':'turret','breakfast_hall':'breakfast'}[p.scene_template]
    for actual, projected in zip(f['players'], p.players):
        assert set(actual) == {'id','name','seat','role','status','portrait_token','color'}
        assert actual['id'] == projected.id and actual['role'] == projected.role
        expected = projected.state
        if p.breakfast and expected == 'alive':
            expected = 'arrived' if projected.id in p.breakfast.arrived_ids else 'unresolved'
        assert actual['status'] == expected
    assert f['arrivals'] == (p.breakfast.arrived_ids if p.breakfast else [])
    assert f['unresolved'] == (p.breakfast.pending_ids if p.breakfast else [])
    assert (f['tally'] is not None) == (time >= 20000)
    if time < 20000 or (38000 <= time < (45000 if pov != 'faithful' else 62000)):
        assert f['target_id'] is None
    if time >= 62000:
        assert f['target_id'] == 'd'
    assert response.headers['cache-control'] == 'no-store'


def test_public_world_comparison(tmp_path):
    first = client(tmp_path)
    data = raw()
    data[0]['payload']['players'][0]['role'] = 'faithful'
    data[0]['payload']['players'][1]['role'] = 'traitor'
    data[3]['payload']['player_id'] = 'e'
    second = client(tmp_path, data)
    assert first.get('/api/meta').content == second.get('/api/meta').content
    for time in [0, 8000, 20000, 30000, 38000, 44999, 50000, 53999, 54000, 58000, 61999]:
        q = {'pov':'faithful','time_ms':time}
        assert first.get('/api/frame', params=q).content == second.get('/api/frame', params=q).content
    # Roles alone cannot influence any frame, including grouping/reveal.
    data[3]['payload']['player_id'] = 'd'
    second = client(tmp_path, data)
    for time in [0, 8000, 20000, 30000, 34000, 38000, 45000, 50000, 54000, 58000, 61999, 62000, 65000]:
        q = {'pov':'faithful','time_ms':time}
        assert first.get('/api/frame', params=q).content == second.get('/api/frame', params=q).content


@pytest.mark.parametrize('query', ['', 'time_ms=0', 'pov=faithful', 'pov=wizard&time_ms=0',
    *['pov=faithful&time_ms='+v for v in ['true','false','-1','65001','NaN','Infinity','1.5','1e3','+1',' 1','0'*5000]],
    'pov=traitor&time_ms=0', 'pov=traitor&viewer_id=b&time_ms=0',
    'pov=faithful&viewer_id=SECRET_UNKNOWN&time_ms=0', 'pov=faithful&time_ms=0&file=/etc/passwd',
    'pov=faithful&time_ms=0&time_ms=1', 'pov=faithful&time_ms=0&viewer_id='])
def test_query_rejection(tmp_path, query):
    r = client(tmp_path).get('/api/frame?'+query)
    assert r.status_code in (400,403)
    assert len(r.content) < 200 and 'SECRET_UNKNOWN' not in r.text
    assert set(r.json()) == {'code','message'}
    assert r.headers['cache-control'] == 'no-store'


def test_ux_static_structure_and_fixed_favicon(tmp_path, monkeypatch):
    from html.parser import HTMLParser
    import traitorsim.director.server as server
    c = client(tmp_path)
    assert c.get('/api/meta').json()['title'] == 'Replay Director'
    html = c.get('/').text
    class Structure(HTMLParser):
        def __init__(self):
            super().__init__(); self.ids = []
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if 'id' in attrs: self.ids.append(attrs['id'])
    structure = Structure(); structure.feed(html)
    assert len(structure.ids) == len(set(structure.ids))
    assert structure.ids.index('beat-title') < structure.ids.index('transport') < structure.ids.index('play') < structure.ids.index('stage')
    assert '<title>Replay Director · TraitorSim</title>' in html
    assert 'Public vote tally (recorded earlier)' in html
    assert 'historical arrival chronology is unavailable' in html
    assert 'Learning lenses, not access controls.' in html
    expected = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#202a29"/><circle cx="16" cy="16" r="10" fill="none" stroke="#b6cbb8" stroke-width="2"/><path d="M13 10l9 6-9 6z" fill="#b6cbb8"/></svg>'
    def no_read(*args): raise AssertionError('request-time file read')
    monkeypatch.setattr(server, '_read_regular', no_read)
    r = c.get('/favicon.ico')
    assert r.status_code == 200 and r.content == expected
    assert r.headers['content-type'] == 'image/svg+xml'
    assert r.headers['x-content-type-options'] == 'nosniff'
    assert "img-src 'self'" in r.headers['content-security-policy']
    assert 'data:' not in r.headers['content-security-policy']
    assert c.head('/favicon.ico').content == b''
    assert c.get('/favicon.ico?file=/etc/passwd').status_code == 400
    assert c.get('/favicon.ico/%2e%2e/etc/passwd').status_code == 404
    assert c.post('/favicon.ico').status_code == 405


def test_meta_and_routes(tmp_path):
    c = client(tmp_path)
    r = c.get('/api/meta', headers={'Origin':'https://evil.invalid'})
    assert set(r.json()) == {'title','session_id','duration_ms','fixture_label','players','beats','media'}
    assert all(set(p) == {'id','name'} for p in r.json()['players'])
    assert r.json()['media'] == []
    assert all(set(b) == {'id','label','start_ms','end_ms'} for b in r.json()['beats'])
    assert 'access-control-allow-origin' not in r.headers
    assert r.headers['cache-control'] == 'no-store'
    for path in ['/', '/index.html', '/player.js', '/style.css', '/healthz']:
        assert c.get(path).status_code == 200
    for path in ['/openapi.json','/docs','/redoc','/manifest.json','/events.jsonl','/synthetic.private-round.json',
                 '/media/manifest.json','/media/%2e%2e/events.jsonl','/%2e%2e/%2e%2e/etc/passwd',
                 '/media/%252e%252e/events.jsonl','/api/frame/%2fetc%2fpasswd','/api/meta%00','/favicon.svg','/favicon.ico/extra','/web/favicon.ico']:
        response = c.get(path)
        assert response.status_code == 404 and len(response.content) < 200
        assert response.headers['cache-control'] == 'no-store'
    r = c.get('/api/meta', headers={'Host':'evil.invalid'})
    assert r.status_code == 400 and set(r.json()) == {'code','message'}
    assert r.headers['cache-control'] == 'no-store'
    assert c.post('/api/frame').status_code == 405


@pytest.mark.parametrize('host', ['localhost','0.0.0.0','::','192.168.1.2','8.8.8.8','100.63.255.255','100.128.0.0','127.0.0.1.evil','100.114.189.93/32','::ffff:100.114.189.93'])
def test_bad_bind(host):
    from traitorsim.director.server import validate_bind
    with pytest.raises(ValueError):
        validate_bind(host)


@pytest.mark.parametrize('host', ['127.0.0.1','127.3.2.1','::1','100.64.0.0','100.114.189.93','100.127.255.255'])
def test_good_bind(host):
    from traitorsim.director.server import validate_bind
    assert validate_bind(host) == host


@pytest.mark.parametrize('mutation', [
    lambda d: d[3].update(session_id='other'), lambda d: d.append(copy.deepcopy(d[0])),
    lambda d: d[1]['payload']['votes'].update(a='a'),
    lambda d: d[1]['payload']['vote_counts'].update(c=True),
    lambda d: d[1]['payload']['votes'].pop('a'),
    lambda d: d[3]['payload'].update(player_id='SECRET_TARGET'),
    lambda d: d[2]['payload'].update(role='traitor'),
    lambda d: d[3]['payload'].update(player_id='a'),
    lambda d: d[3]['payload'].update(player_id='c'),
    lambda d: d[3]['payload'].update(private_reasoning='SECRET_OPPONENT'),
    lambda d: d[1].update(event_id='SECRET_ID'),
    lambda d: d[3].update(type='recruitment'),
    lambda d: d[3].update(type='endgame'),
    lambda d: d[0]['payload']['players'][0].update(role='SECRET_ROLE'),
])
def test_startup_fail_closed(tmp_path, mutation):
    data = raw(); mutation(data)
    with pytest.raises(ValueError) as exc:
        client(tmp_path, data)
    assert str(exc.value) == 'Director startup rejected invalid configuration or source.'


def test_path_admission(tmp_path):
    from traitorsim.director.server import create_app, MAX_SOURCE_BYTES
    p = tmp_path/'source'; p.symlink_to(FIXTURE.resolve())
    for path in [p, tmp_path, tmp_path/'..'/'absent']:
        with pytest.raises(ValueError): create_app(path, 'demo')
    p.unlink(); p.write_bytes(b' '*(MAX_SOURCE_BYTES+1))
    with pytest.raises(ValueError): create_app(p, 'demo')
    p.write_text('{"x":1,"x":2}\n')
    with pytest.raises(ValueError): create_app(p, 'demo')


def test_exact_host_including_ipv6(tmp_path):
    from traitorsim.director.server import create_app
    c = TestClient(create_app(FIXTURE, 'demo', allowed_hosts=['[::1]', 'testserver']))
    assert c.get('/healthz', headers={'Host':'[::1]:8796'}).status_code == 200
    for host in ['testserver:evil', 'testserver:8796:evil', 'testserver@evil', '[::1].evil', 'testserver:99999']:
        assert c.get('/api/meta', headers={'Host':host}).status_code == 400
    assert c.get('/api/meta', headers=[('Host','testserver'),('Host','evil')]).status_code == 400


def test_raw_host_rejected_before_url_parsing(tmp_path, monkeypatch):
    from starlette.requests import HTTPConnection
    c = client(tmp_path)
    parsed = []
    def premature_url(self):
        parsed.append(True)
        raise ValueError('Invalid IPv6 URL')
    monkeypatch.setattr(HTTPConnection, 'url', property(premature_url))
    r = c.get('/api/meta', headers={'Host':'[::1].evil'})
    assert r.status_code == 400 and len(r.content) < 200
    assert r.json() == {'code':'invalid_request', 'message':'Request is not valid.'}
    assert not parsed


@pytest.mark.parametrize('count,ban_role', [(0, 'faithful'), (1, 'traitor')])
def test_role_constraint_startup_generic(tmp_path, count, ban_role):
    data = raw()
    for p in data[0]['payload']['players']: p['role'] = None
    data[0]['payload']['num_traitors'] = count
    data[2]['payload']['role'] = ban_role
    with pytest.raises(ValueError, match='^Director startup rejected invalid configuration or source\\.$'):
        client(tmp_path, data)


def test_cli_exact_proxy_no_bind(monkeypatch):
    from traitorsim.director.server import main
    import uvicorn
    calls = []
    monkeypatch.setattr(uvicorn, 'run', lambda app, **kwargs: calls.append(kwargs))
    args = ['--events', str(FIXTURE), '--session', 'demo']
    assert main(args + ['--host','100.114.189.93','--port','8796','--allowed-host','replay-director.ts.rbnk.uk']) == 0
    assert calls == [dict(host='100.114.189.93',port=8796,proxy_headers=True,forwarded_allow_ips='127.0.0.1',access_log=False,server_header=False)]
    for extra in [['--trusted-proxy','*'],['--trusted-proxy','localhost'],['--host','0.0.0.0'],['--port','0'],['--allowed-host','*']]:
        with pytest.raises(SystemExit) as exc: main(args + extra)
        assert exc.value.code == 2
    assert len(calls) == 1


def test_optional_roles_unknown_http(tmp_path):
    data = raw()
    for p in data[0]['payload']['players']: p.pop('role')
    c = client(tmp_path, data)
    f = c.get('/api/frame?pov=omniscient&time_ms=0').json()
    assert all(p['role'] is None for p in f['players'])
    assert c.get('/api/frame?pov=traitor&viewer_id=a&time_ms=0').status_code == 403


def test_all_known_faithful_victims_http(tmp_path):
    # Fixed known traitor stays present throughout; no role-dependent pruning.
    frames = {}
    for victim in ['b','d','e','f']:
        data = raw(); data[3]['payload']['player_id'] = victim
        c = client(tmp_path, data)
        for t in [0,8000,20000,30000,38000,44999,53999,54000,58000,61999]:
            response = c.get('/api/frame',params={'pov':'faithful','time_ms':t})
            f = response.json()
            assert [p['id'] for p in f['players']] == ['a','b','c','d','e','f']
            assert f['players'][0]['role'] is None
            if t >= 50000:
                assert len(f['unresolved']) >= 2 and victim in f['unresolved']
            key = (t, tuple(f['unresolved']))
            assert frames.setdefault(key,response.content) == response.content


def test_prior_eliminations_rejected_at_http_startup(tmp_path):
    data = raw()
    later = copy.deepcopy(data[1:])
    for e in later: e['day'] = 2
    later[0]['payload'] = {'votes':{'a':'b','b':'e','e':'b','f':'b'}, 'vote_counts':{'b':3,'e':1}}
    later[1]['payload'] = {'player_id':'b'}
    later[2]['payload'] = {'player_id':'e'}
    c = client(tmp_path, data + later)
    f = c.get('/api/frame?pov=faithful&time_ms=0').json()
    assert f['players'][2]['status'] == 'banished' and f['players'][3]['status'] == 'murdered'
    for victim in ['c','d']:
        wrong = copy.deepcopy(later); wrong[2]['payload']['player_id'] = victim
        with pytest.raises(ValueError): client(tmp_path, data + wrong)
    later[0]['payload']['votes']['d'] = 'b'
    with pytest.raises(ValueError): client(tmp_path, data + later)


def test_final_traitor_and_unsupported_tie_startup(tmp_path):
    data = raw()
    data[0]['payload']['players'][0]['role'] = 'faithful'
    data[0]['payload']['players'][2]['role'] = 'traitor'
    data[2]['payload']['role'] = 'traitor'
    with pytest.raises(ValueError): client(tmp_path, data)
    data = raw()
    data[1]['payload'].update(votes={'a':'c','b':'c','c':'b','d':'b','e':'c','f':'b'},vote_counts={'c':3,'b':3},random_resolution=True)
    with pytest.raises(ValueError): client(tmp_path, data)


def media_fixture(tmp_path):
    # Deliberately NOT playable media: hashing/allowlist tests only.
    root = tmp_path/'media'; root.mkdir()
    media = []
    for i, (scene, start) in enumerate([('round-table',0),('turret',38000),('breakfast',50000)]):
        stem = f'{i:02d}-{scene}'
        video = b'NOT VIDEO '+stem.encode(); poster = b'NOT JPEG '+stem.encode()
        (root/(stem+'.mp4')).write_bytes(video); (root/(stem+'.jpg')).write_bytes(poster)
        media.append(dict(scene=scene,url='/media/'+stem+'.mp4',poster_url='/media/'+stem+'.jpg',
            start_ms=start,end_ms=start+5000,label='AI DRAMATIZATION — NOT GAME FOOTAGE',
            sha256=hashlib.sha256(video).hexdigest(),poster_sha256=hashlib.sha256(poster).hexdigest(),source_sha256='0'*64))
    manifest = dict(version=1,kind='editorial-atmosphere',model='minimax/h3-max/text-to-video',
        estimated_cost_usd='1.20',billing_verified=False,source_event_ids=[],duration_ms=15000,review='Test bytes only',media=media)
    (root/'manifest.json').write_text(json.dumps(manifest))
    return root, manifest


def test_media_admission_and_range(tmp_path):
    root, manifest = media_fixture(tmp_path)
    c = client(tmp_path, media_root=root)
    meta = c.get('/api/meta').json()
    assert len(meta['media']) == 3 and all(set(m) == {'scene','url','poster_url','start_ms','end_ms','label'} for m in meta['media'])
    url = meta['media'][0]['url']
    assert c.get(url).content == (root/'00-round-table.mp4').read_bytes()
    r = c.get(url, headers={'Range':'bytes=0-2'})
    assert r.status_code == 206 and r.content == b'NOT'
    assert r.headers['content-type'] == 'video/mp4'
    assert c.get(url, headers={'Range':'bytes=99999-'}).status_code == 416
    # Startup snapshot: later replacement cannot serve unaudited bytes.
    (root/'00-round-table.mp4').write_bytes(b'changed')
    assert c.get(url).content.startswith(b'NOT VIDEO')
    with pytest.raises(ValueError): client(tmp_path, media_root=root)


@pytest.mark.parametrize('change', ['hash','url','duplicate','time','bool','extra','source','symlink','missing','keys'])
def test_bad_media(tmp_path, change):
    root, manifest = media_fixture(tmp_path)
    slot = manifest['media'][0]
    if change == 'hash': slot['sha256'] = 'x'*64
    if change == 'url': slot['url'] = '/media/../events.jsonl'
    if change == 'duplicate': manifest['media'][1] = dict(slot)
    if change == 'time': slot['end_ms'] = 6000
    if change == 'bool': slot['start_ms'] = False
    if change == 'extra': slot['secret'] = 'hidden'
    if change == 'source': manifest['source_event_ids'] = ['SECRET_EVENT']
    if change == 'symlink':
        p = root/'00-round-table.mp4'; p.unlink(); p.symlink_to(root/'01-turret.mp4')
    if change == 'missing': slot.pop('source_sha256')
    text = json.dumps(manifest)
    if change == 'keys': text = text.replace('"version": 1', '"version": 1, "version": 1')
    (root/'manifest.json').write_text(text)
    with pytest.raises(ValueError): client(tmp_path, media_root=root)
