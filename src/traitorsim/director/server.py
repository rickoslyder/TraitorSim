"""Read-only educational replay HTTP adapter. No engine/provider entry points."""
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import stat
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import Field
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, Response

from .cli import _json
from .compiler import SCHEDULE, _compile_records
from .models import Boundary, DirectorFrame, InputEvent
from .projection import project_frame

MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_MEDIA_BYTES = 32 * 1024 * 1024  # per file; six exact files at most
MAX_QUERY_BYTES = 1024
STARTUP_ERROR = 'Director startup rejected invalid configuration or source.'
MEDIA_LABEL = 'AI DRAMATIZATION — NOT GAME FOOTAGE'
MEDIA_FIELDS = {'scene', 'url', 'poster_url', 'start_ms', 'end_ms', 'label'}
COLORS = dict(slate='#81909b', ochre='#b69b62', teal='#729c97', plum='#a28ba5', copper='#b18a72', navy='#788ba8')
SCENES = {'round_table': 'round-table', 'traitors_turret': 'turret', 'breakfast_hall': 'breakfast'}
LABELS = {'orientation': 'Orientation', 'deliberation': 'Deliberation', 'vote': 'Recorded vote',
          'banishment': 'Banishment', 'turret': 'The turret', 'breakfast': 'Breakfast'}
HASH = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class MediaSlot(Boundary):
    scene: Literal['round-table', 'turret', 'breakfast']
    url: str
    poster_url: str
    start_ms: int
    end_ms: int
    label: Literal['AI DRAMATIZATION — NOT GAME FOOTAGE']
    sha256: HASH
    poster_sha256: HASH
    source_sha256: HASH


class MediaManifest(Boundary):
    version: int
    kind: Literal['editorial-atmosphere']
    model: Literal['minimax/h3-max/text-to-video']
    estimated_cost_usd: Literal['1.20']
    billing_verified: bool
    source_event_ids: list[str]
    duration_ms: int
    review: Annotated[str, Field(min_length=1, max_length=4096)]
    media: Annotated[list[MediaSlot], Field(min_length=3, max_length=3)]


def _read_regular(path, cap):
    """Pinned O_NOFOLLOW walk from /; no symlinks in ANY component, even races.

    Snapshot bytes, never later reopen a path to serve unchecked replacements.
    """
    path = Path(path)
    if '..' in path.parts:
        raise ValueError('path')
    path = path.absolute()
    directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > cap:
                raise ValueError('file')
            data = stream.read(cap + 1)
            if len(data) > cap:
                raise ValueError('size')
            return data
    finally:
        os.close(directory)


def _media(root):
    if root is None:
        return [], {}
    root = Path(root)
    m = MediaManifest.model_validate(_json(_read_regular(root / 'manifest.json', 65536).decode('utf-8')))
    if m.version != 1 or m.billing_verified or m.source_event_ids or m.duration_ms != 15000:
        raise ValueError('manifest')
    assets = {}
    public = []
    for i, (slot, scene, start) in enumerate(zip(m.media, ('round-table','turret','breakfast'), (0,38000,50000))):
        stem = f'{i:02d}-{scene}'
        if (slot.scene, slot.url, slot.poster_url, slot.start_ms, slot.end_ms) != (
            scene, f'/media/{stem}.mp4', f'/media/{stem}.jpg', start, start + 5000
        ):
            raise ValueError('media identity or timing')
        for url, expected, mime in [(slot.url, slot.sha256, 'video/mp4'), (slot.poster_url, slot.poster_sha256, 'image/jpeg')]:
            data = _read_regular(root / url.removeprefix('/media/'), MAX_MEDIA_BYTES)
            if not data or hashlib.sha256(data).hexdigest() != expected:
                raise ValueError('media hash')
            assets[url] = (data, mime)
        public.append(slot.model_dump(include=MEDIA_FIELDS))
    return public, assets


def adapt_frame(f: DirectorFrame) -> dict:
    """Only projected fields enter this function. No private round argument."""
    arrivals = list(f.breakfast.arrived_ids) if f.breakfast else []
    pending = list(f.breakfast.pending_ids) if f.breakfast else []
    players = []
    sources = set()
    for p in f.players:
        sources.add(p.source_event_id)
        sources.update(s for s in (p.role_source_id, p.elimination_source_id) if s)
        status = p.state
        if f.breakfast and status == 'alive':
            if p.id in arrivals:
                status = 'arrived'
            elif p.id in pending:
                status = 'unresolved'
        players.append(dict(id=p.id, name=p.name, seat=p.seat_index + 1, role=p.role,
                            status=status, portrait_token=p.name[:2].upper(), color=COLORS[p.palette]))
    beat_sources = []
    target = None
    role = None
    if f.phase == 'orientation':
        beat_sources = sorted(sources)
    if f.vote:
        sources.add(f.vote.source_event_id)
        if f.phase == 'vote':
            target = f.vote.winner
            beat_sources = [f.vote.source_event_id]
    if f.banishment:
        sources.add(f.banishment.source_event_id)
        if f.phase == 'banishment':
            target = f.banishment.player_id
            role = next(p.role for p in f.players if p.id == target)
            beat_sources = [f.banishment.source_event_id]
    if f.murder:
        sources.add(f.murder.source_event_id)
        if f.phase in ('turret', 'breakfast'):
            target = f.murder.player_id
            beat_sources = [f.murder.source_event_id]
    # Fixed text / projected public messages only; no private coverage metadata.
    notes = ['Lenses are educational choices, not authentication or multiuser secrecy. Omniscient is a deliberate spoiler choice.',
             'Seat layout and monograms are editorial.']
    if f.breakfast:
        notes.extend([f.breakfast.label, f.breakfast.staging_note])
    gaps = []
    if f.phase == 'deliberation':
        gaps = ['Individual accusations not recorded']
    elif f.phase == 'turret':
        gaps = ['Traitor discussion not recorded', 'Murder candidate shortlist not recorded']
    elif f.phase == 'breakfast':
        gaps = ['Breakfast arrival order not recorded']
    return dict(time_ms=f.time_ms, duration_ms=f.duration_ms, pov=f.pov, scene=SCENES[f.scene_template],
        beat=dict(id=f.phase, label=LABELS[f.phase], status=f.scene_status, source_event_ids=beat_sources),
        title=LABELS[f.phase], message=' · '.join(f.messages) or 'Recorded state at the current presentation time.',
        players=players,
        tally=[dict(player_id=p, count=n) for p,n in f.vote.tallies.items()] if f.vote else None,
        ballots=[dict(voter_id=p, target_id=t) for p,t in f.vote.ballots.items()] if f.vote else None,
        target_id=target, revealed_role=role, arrivals=arrivals, unresolved=pending,
        gaps=gaps, notes=notes, source_event_ids=sorted(sources))


def _error(status):
    messages = {400: ('invalid_request', 'Request is not valid.'), 403: ('unavailable_view', 'This view is unavailable for that selection.'),
                404: ('not_found', 'Resource not available.'), 405: ('method_not_allowed', 'Method not available.'),
                416: ('invalid_range', 'Requested media range is not available.')}
    code, message = messages.get(status, ('unavailable', 'Presentation is temporarily unavailable.'))
    return JSONResponse({'code':code, 'message':message}, status_code=status, headers={'Cache-Control':'no-store'})


def _hosts(hosts):
    if hosts is None:
        return ['127.0.0.1', '[::1]']
    if not isinstance(hosts, (list, tuple)) or not hosts:
        raise ValueError('hosts')
    for host in hosts:
        if type(host) is not str or len(host) > 253 or not (
            host == '[::1]' or re.fullmatch(r'[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*', host)
        ):
            raise ValueError('host')
    return list(hosts)


class ExactTrustedHostMiddleware(TrustedHostMiddleware):
    """TrustedHost's policy, with strict ports, duplicate rejection and IPv6.

    Upstream splits on the first colon, rejecting [::1] and admitting malformed
    port suffixes. No wildcard patterns or DNS resolution are used here.
    """
    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        hosts = [v.decode('latin-1') for k,v in scope['headers'] if k.lower() == b'host']
        match = re.fullmatch(r'(\[::1\]|[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)(?::([0-9]{1,5}))?', hosts[0]) if len(hosts) == 1 else None
        if not match or match[1].lower() not in {h.lower() for h in self.allowed_hosts} or (match[2] and not 1 <= int(match[2]) <= 65535):
            return await _error(400)(scope, receive, send)
        return await self.app(scope, receive, send)


def create_app(events_path, session_id, day=None, media_root=None, allowed_hosts=None, fixture_label=''):
    """Read/compile the source once at factory time; no writes, listeners or agents.

    Core project_frame retains its own per-call canonical artifact revalidation.
    """
    try:
        hosts = _hosts(allowed_hosts)
        if type(fixture_label) is not str or len(fixture_label) > 160 or any(ord(c) < 32 for c in fixture_label):
            raise ValueError('label')
        lines = _read_regular(events_path, MAX_SOURCE_BYTES).decode('utf-8').splitlines()
        if not lines or len(lines) > 100000:
            raise ValueError('events')
        records = [InputEvent.model_validate(_json(line)) for line in lines]
        private = _compile_records(records, session_id, day)
        initial = project_frame(private, 'faithful', 0)
        media, assets = _media(media_root)
        web = Path(__file__).parent / 'web'
        for name, mime in [('index.html','text/html'), ('player.js','text/javascript'), ('style.css','text/css')]:
            assets['/'+name] = (_read_regular(web/name, 1024*1024), mime)
        assets['/'] = assets['/index.html']
        assets['/favicon.ico'] = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#202a29"/><circle cx="16" cy="16" r="10" fill="none" stroke="#b6cbb8" stroke-width="2"/><path d="M13 10l9 6-9 6z" fill="#b6cbb8"/></svg>', 'image/svg+xml')
        meta = dict(title='Replay Director', session_id=initial.session_id, duration_ms=65000,
                    fixture_label=fixture_label, players=[dict(id=p.id,name=p.name) for p in initial.players],
                    beats=[dict(id=b[0], label=f'Beat {i+1}', start_ms=b[1], end_ms=b[2]) for i,b in enumerate(SCHEDULE)], media=media)
    except Exception:
        raise ValueError(STARTUP_ERROR) from None

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, debug=False)
    app.router.redirect_slashes = False
    app.add_middleware(ExactTrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)

    @app.middleware('http')
    async def boundary(request, call_next):
        if len(request.scope.get('query_string', b'')) > MAX_QUERY_BYTES or len(request.scope.get('raw_path', b'')) > 1024:
            return _error(400)
        if request.scope.get('path') != '/api/frame' and request.scope.get('query_string'):
            return _error(400)
        try:
            response = await call_next(request)
        except Exception:
            response = _error(500)
        if response.status_code >= 400:
            response = _error(response.status_code)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Cross-Origin-Resource-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return _error(exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return _error(400)

    @app.get('/healthz')
    def health():
        return {'status':'ok'}

    @app.get('/api/meta')
    def metadata():
        return JSONResponse(meta)

    @app.get('/api/frame')
    def frame(request: Request):
        q = request.query_params
        if len(q.multi_items()) != len(q) or set(q) - {'pov','time_ms','viewer_id'}:
            return _error(400)
        pov, time, viewer = q.get('pov'), q.get('time_ms'), q.get('viewer_id')
        if pov not in ('faithful','traitor','omniscient') or not time or not re.fullmatch(r'(?:0|[1-9][0-9]{0,4})', time) or int(time) > 65000:
            return _error(400)
        if viewer is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', viewer):
            return _error(400)
        try:
            projected = project_frame(private, pov, int(time), viewer)
        except ValueError:
            return _error(403)
        return JSONResponse(adapt_frame(projected))

    def asset_endpoint(data, mime):
        def endpoint(request: Request):
            headers = {'Accept-Ranges':'bytes'}
            range_value = request.headers.get('range')
            if range_value and mime in ('video/mp4', 'image/jpeg'):
                match = re.fullmatch(r'bytes=([0-9]{0,10})-([0-9]{0,10})', range_value)
                if not match or not any(match.groups()):
                    return _error(416)
                a, b = match.groups()
                if a:
                    start, end = int(a), min(int(b), len(data)-1) if b else len(data)-1
                else:
                    start, end = max(0,len(data)-int(b)), len(data)-1
                if start > end or start >= len(data):
                    return _error(416)
                headers['Content-Range'] = f'bytes {start}-{end}/{len(data)}'
                return Response(data[start:end+1], 206, media_type=mime, headers=headers)
            return Response(data, media_type=mime, headers=headers)
        return endpoint

    for url, (data, mime) in assets.items():
        app.add_api_route(url, asset_endpoint(data, mime), methods=['GET','HEAD'], include_in_schema=False)
    return app


def validate_bind(host):
    if type(host) is not str or '%' in host:
        raise ValueError('bind')
    address = ipaddress.ip_address(host)
    if not (address.is_loopback or (isinstance(address, ipaddress.IPv4Address) and address in ipaddress.ip_network('100.64.0.0/10'))):
        raise ValueError('bind')
    return host


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'director: invalid command-line arguments\n')


def main(argv=None):
    parser = SafeParser(description=__doc__)
    parser.add_argument('--events', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--day', type=int)
    parser.add_argument('--media-root')
    parser.add_argument('--fixture-label', default='')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8796)
    parser.add_argument('--allowed-host', action='append')
    parser.add_argument('--trusted-proxy', default='127.0.0.1')
    args = parser.parse_args(argv)
    try:
        validate_bind(args.host)
        if '%' in args.trusted_proxy:
            raise ValueError('proxy')
        proxy = str(ipaddress.ip_address(args.trusted_proxy))
        if not 1 <= args.port <= 65535:
            raise ValueError('port')
        hosts = args.allowed_host or [f'[{args.host}]' if ':' in args.host else args.host]
        app = create_app(args.events, args.session, args.day, args.media_root, hosts, args.fixture_label)
    except Exception:
        parser.exit(2, 'director: invalid configuration or source\n')
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, proxy_headers=True,
                forwarded_allow_ips=proxy, access_log=False, server_header=False)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
