// Presentation slices only. No raw event, artifact, or manifest access.
export const DURATION = 65000;
export function clampTime(value, duration = DURATION) {
  return Math.max(0, Math.min(duration, Math.floor(Number.isFinite(value) ? value : 0)));
}
export function formatTime(value) {
  const seconds = Math.floor(clampTime(value) / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
export function beatTime(beats, time, direction, duration = DURATION) {
  const starts = [...new Set(beats.map(b => clampTime(b.start_ms, duration)))].sort((a,b) => a-b);
  return direction < 0 ? (starts.filter(t => t < time).at(-1) ?? 0) : (starts.find(t => t > time) ?? duration);
}
export function frameURL(pov, time, viewer = '') {
  const params = new URLSearchParams({pov, time_ms: String(clampTime(time))});
  if (viewer) params.set('viewer_id', viewer);
  return `/api/frame?${params}`;
}
function localURL(url) {
  return typeof url === 'string' && /^\/(?!\/)[^\\\s]*$/.test(url);
}
export function mediaAt(media, time, scene, reduced = false) {
  // Enforce a maximum of three declared, non-overlapping windows, five seconds each.
  const slots = []; let end = -1;
  for (const clip of (media ?? []).slice(0,3)) {
    if (!localURL(clip.url) || !localURL(clip.poster_url) || !Number.isFinite(clip.start_ms) || !Number.isFinite(clip.end_ms)) continue;
    const stop = Math.min(clip.end_ms, clip.start_ms + 5000, DURATION);
    if (clip.start_ms < 0 || clip.start_ms < end || stop <= clip.start_ms) continue;
    slots.push({...clip, end_ms:stop}); end = stop;
  }
  const clip = slots.find(c => c.scene === scene && time >= c.start_ms && time < c.end_ms);
  return clip ? {...clip, offset:(time-clip.start_ms)/1000, loop:false, autoplay:!reduced} : null;
}
export function viewModel(frame) {
  if (!frame) return null;
  return {...frame, sceneCaption:frame.scene==='turret' ? 'Attendance and dialogue not recorded' : 'State map — not room attendance', players: frame.players.map(p => ({...p, role:p.role ?? 'Role hidden', absent:['banished','murdered'].includes(p.status), color:/^#[0-9a-f]{6}$/i.test(p.color) ? p.color : '#71877c'})).sort((a,b)=>a.seat-b.seat || a.id.localeCompare(b.id))};
}
function textElement(doc, tag, value, className = '') {
  const element = doc.createElement(tag); element.textContent = String(value ?? ''); element.className = className; return element;
}
export function renderTokens(root, vm, doc = document) {
  root.replaceChildren();
  if (!vm || vm.scene==='turret') return;
  for (const [index,p] of vm.players.entries()) {
    const token = doc.createElement('li'); token.className = `seat${p.absent ? ' absent' : ''}`;
    token.dataset.status = p.status;
    const angle = index / Math.max(vm.players.length,1) * Math.PI * 2 - Math.PI/2;
    token.style.setProperty('--x', `${50 + 40*Math.cos(angle)}%`);
    token.style.setProperty('--y', `${50 + 39*Math.sin(angle)}%`);
    token.style.setProperty('--ry', String(.5 + .45*Math.sin(angle)));
    token.style.setProperty('--identity',p.color);
    token.append(textElement(doc,'span',p.portrait_token,'portrait'),textElement(doc,'strong',p.name,'name'),textElement(doc,'span',`Seat ${p.seat} · ${p.status}`,'status'),textElement(doc,'span',p.role,'role'));
    root.append(token);
  }
}
export async function fetchJSON(url, {signal} = {}) {
  const response = await fetch(url,{signal,cache:'no-store',credentials:'same-origin'});
  if (!response.ok) {const error = new Error('Presentation request failed'); error.status = response.status; throw error;}
  return response.json();
}
// Rate limit the actual network boundary, including scrubs and the terminal slice.
export function boundedFetch(fetcher = fetchJSON) {
  let last = -Infinity;
  return (url, {signal} = {}) => new Promise((resolve,reject) => {
    let timer;
    const cancel = () => {clearTimeout(timer);reject(new DOMException('Request cancelled','AbortError'));};
    const run = () => {
      if(signal?.aborted) {cancel();return;}
      const wait = 250 - (performance.now()-last);
      if(wait>0) {timer=setTimeout(run,Math.ceil(wait));return;}
      signal?.removeEventListener('abort',cancel);last=performance.now();
      try {resolve(fetcher(url,{signal}));} catch(error) {reject(error);}
    };
    signal?.addEventListener('abort',cancel,{once:true});run();
  });
}
export function createController({duration = DURATION, beats = [], fetchFrame = boundedFetch(), now = () => performance.now(), onChange = () => {}} = {}) {
  let state = {time:0, playing:false, pov:'faithful', viewer:'', frame:null, error:null, loading:false};
  let generation = 0, abort, pending = false, lastFetch = -Infinity, anchor = 0, anchorTime = 0;
  const emit = () => onChange({...state});
  const invalidate = () => {generation++; abort?.abort(); pending=false; state.frame=null; state.error=null; state.loading=false;};
  function request() {
    abort?.abort(); abort = new AbortController(); const current = ++generation;
    pending = true; lastFetch = now(); state.loading=true; emit();
    const timer = setTimeout(() => {if(current === generation) fail(new Error('timeout'));},10000);
    timer.unref?.();
    function fail(error) {
      if(current !== generation) return;
      invalidate(); state.playing=false;
      state.error = [400,403].includes(error.status) ? 'This view is unavailable for that selection. Traitor view requires selecting a known traitor; no roles have been disclosed.' : 'The presentation could not be loaded. Playback paused; retry to continue.';
      emit();
    }
    let result;
    try {result = fetchFrame(frameURL(state.pov,state.time,state.viewer),{signal:abort.signal});} catch(error) {result=Promise.reject(error);}
    Promise.resolve(result).then(frame => {
      if(current !== generation) return;
      if(!frame || frame.pov !== state.pov || !Array.isArray(frame.players) || !frame.beat) throw Error('Invalid presentation');
      pending=false; state.loading=false; state.frame=frame; state.error=null; emit();
    }).catch(fail).finally(()=>clearTimeout(timer));
  }
  function seek(time) {invalidate(); state.time=clampTime(time,duration); anchor=now(); anchorTime=state.time; if(state.time===duration) state.playing=false; emit(); request();}
  const api = {
    get state(){return {...state};},
    seek,
    setLens(pov,viewer='') {invalidate(); state.pov=pov; state.viewer=viewer; state.playing=false; emit(); request();},
    retry(){seek(state.time);},
    restart(){state.playing=false;seek(0);},
    step(direction){seek(beatTime(beats,state.time,direction,duration));},
    play(){if(state.error) return; if(state.time>=duration) seek(0); anchor=now(); anchorTime=state.time;state.playing=true;emit();},
    pause(){if(state.playing) state.time=clampTime(anchorTime+now()-anchor,duration);state.playing=false;emit();},
    tick(){
      if(!state.playing) return;
      state.time=clampTime(anchorTime+now()-anchor,duration);
      if(state.time===duration) {state.playing=false; invalidate();emit();request();return;}
      emit(); if(!pending && now()-lastFetch>=250) request();
    },
    dispose(){invalidate();state.playing=false;emit();}
  };
  return api;
}

export function initPlayer(doc = document) {
  const $ = id => doc.getElementById(id);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let meta, controller, previousFrame, announced = '', mediaKey = '', mediaFailed = false, mediaTimer;
  const video=$('atmosphere'), poster=$('poster');
  function clearMedia() {
    clearTimeout(mediaTimer); video.pause();video.removeAttribute('src');video.load();video.hidden=true;
    poster.hidden=true;poster.removeAttribute('src');$('media-label').hidden=true;mediaKey='';mediaFailed=false;
  }
  function mediaFailure() {mediaFailed=true;video.pause();video.hidden=true;poster.hidden=true;$('media-status').textContent='Atmosphere unavailable · deterministic scene retained';}
  video.addEventListener('error',mediaFailure); poster.addEventListener('error',mediaFailure);
  video.addEventListener('ended',()=>{video.hidden=true;$('media-status').textContent='Atmosphere clip complete · deterministic scene retained';});
  function syncMedia(state) {
    const slot = !state.error && state.frame && mediaAt(meta.media,state.time,state.frame.scene,reduced.matches);
    if(!slot) {if(mediaKey) clearMedia();$('media-status').textContent='Deterministic scene · no game footage';return;}
    const key = `${slot.url}:${slot.start_ms}`;
    if(key!==mediaKey) {
      clearMedia();mediaKey=key;$('media-label').hidden=false;poster.hidden=false;poster.src=slot.poster_url;
      if(!reduced.matches) {video.src=slot.url;video.muted=true;video.playsInline=true;video.loop=false;video.load();}
      mediaTimer=setTimeout(()=>{if(mediaKey===key && ((!reduced.matches && video.readyState<2) || !poster.complete)) mediaFailure();},4000);
    }
    if(mediaFailed) return;
    $('media-status').textContent=reduced.matches ? 'Reduced motion · static AI atmosphere' : 'Optional AI atmosphere · maximum five seconds';
    if(reduced.matches) {video.pause();video.hidden=true;return;}
    if(video.readyState>=1 && Math.abs(video.currentTime-slot.offset)>.3) video.currentTime=slot.offset;
    video.hidden=video.readyState<2 || video.ended;
    if(state.playing && !video.ended && video.paused) video.play().catch(()=>{if(mediaKey===key) mediaFailure();});
    if(!state.playing) video.pause();
  }
  function lines(id, values) {$(id).replaceChildren(...values.map(value=>textElement(doc,'li',value)));}
  function render(state) {
    // Ordinary polls retain the authorized frame; explicit invalidation clears it.
    if(state.error) state={...state,frame:null};
    $('scrub').value=state.time;$('clock').textContent=`${formatTime(state.time)} / ${formatTime(DURATION)}`;
    $('play').textContent=state.playing?'Pause':'Play';$('play').setAttribute('aria-pressed',String(state.playing));
    $('error').textContent=state.error ?? ''; $('retry').hidden=!state.error;
    if(state.frame!==previousFrame) {
      previousFrame=state.frame;
      // Replace every potentially privileged surface, including the open provenance drawer.
      $('seats').replaceChildren(); for(const id of ['tally','ballots','arrivals','unresolved','sources','gaps','notes']) $(id).replaceChildren();
      for(const id of ['outcome','state-message','beat-status','scene-title']) $(id).textContent='';
      $('stage').dataset.scene='round-table';
      $('table-diagram').hidden=true;
      $('scene-caption').textContent='No current state map';
      if(!state.frame) {clearMedia();announced='';$('beat-live').textContent='';$('beat-title').textContent=state.error?'Presentation unavailable':'Loading presentation';$('coverage').textContent='No current frame. Previous view cleared.';}
      else {
        const vm=viewModel(state.frame); const name=id=>vm.players.find(p=>p.id===id)?.name ?? id;
        $('stage').dataset.scene=vm.scene; $('scene-title').textContent=({'round-table':'The round table',turret:'The turret',breakfast:'Breakfast'})[vm.scene] ?? 'Recorded space';
        $('table-diagram').hidden=vm.scene==='turret';
        $('scene-caption').textContent=vm.sceneCaption;
        if(vm.scene==='turret') $('scene-title').textContent=vm.sceneCaption;
        $('beat-title').textContent=vm.title; $('state-message').textContent=vm.message;$('beat-status').textContent=vm.beat.status;
        renderTokens($('seats'),vm,doc);
        $('coverage').textContent=`Frame at ${formatTime(vm.time_ms)} · ${vm.beat.label} · ${vm.beat.status}`;
        lines('tally',vm.tally===null?['Vote tally not available in this frame.']:vm.tally.map(t=>`${name(t.player_id)} — ${t.count} votes`));
        lines('ballots',vm.ballots===null?['Individual ballots not available in this frame.']:vm.ballots.map(b=>`${name(b.voter_id)} → ${name(b.target_id)}`));
        $('outcome').textContent=vm.target_id ? `Recorded selection: ${name(vm.target_id)}${vm.revealed_role ? ` · Revealed role: ${vm.revealed_role}` : ''}` : 'No selection disclosed in this frame.';
        lines('arrivals',vm.arrivals.length?vm.arrivals.map(name):['No arrivals disclosed.']);
        lines('unresolved',vm.unresolved.length?vm.unresolved.map(name):['No unresolved identities listed.']);
        lines('sources',[...new Set([...vm.source_event_ids,...vm.beat.source_event_ids])].length ? [...new Set([...vm.source_event_ids,...vm.beat.source_event_ids])] : ['No source event IDs supplied for this beat.']);
        lines('gaps',vm.gaps.length?vm.gaps:['No additional coverage gaps supplied.']);lines('notes',vm.notes.length?vm.notes:['No editorial notes supplied.']);
        if(announced!==vm.beat.id) {announced=vm.beat.id;$('beat-live').textContent=`${vm.title}. ${vm.beat.status}.`;}
      }
    }
    if(state.error) {$('beat-title').textContent='Presentation unavailable';$('beat-live').textContent=state.error;}
    syncMedia(state);
  }
  async function load() {
    $('load-retry').hidden=true;
    try {
      meta=await fetchJSON('/api/meta',{signal:AbortSignal.timeout(10000)});
      if(meta.duration_ms!==DURATION || !Array.isArray(meta.players) || !Array.isArray(meta.beats)) throw Error('Invalid metadata');
      $('replay-title').textContent=meta.title; $('fixture').textContent=[...new Set(['Synthetic demonstration', meta.fixture_label].filter(Boolean))].join(' · ');
      $('session').textContent=`Session ${meta.session_id}`;
      $('viewer').replaceChildren(textElement(doc,'option','Spectator / no viewer'));
      $('viewer').firstChild.value='';
      for(const p of meta.players) {const option=textElement(doc,'option',p.name);option.value=p.id;$('viewer').append(option);}
      $('beats').replaceChildren(...meta.beats.map((beat,i)=>{const button=textElement(doc,'button',`Beat ${i+1} · ${formatTime(beat.start_ms)}`);button.type='button';button.addEventListener('click',()=>controller.seek(beat.start_ms));return button;}));
      controller=createController({beats:meta.beats,onChange:render}); $('transport').disabled=false;$('lenses').disabled=false;
      controller.seek(0);
    } catch { $('error').textContent='Replay metadata unavailable. Retry when the presentation adapter is ready.';$('load-retry').hidden=false; }
  }
  $('load-retry').addEventListener('click',load);
  $('play').addEventListener('click',()=>controller.state.playing?controller.pause():controller.play());
  $('previous').addEventListener('click',()=>controller.step(-1));$('next').addEventListener('click',()=>controller.step(1));$('restart').addEventListener('click',()=>controller.restart());
  $('scrub').addEventListener('input',e=>controller.seek(Number(e.target.value)));$('retry').addEventListener('click',()=>controller.retry());
  for(const id of ['pov','viewer']) $(id).addEventListener('change',()=>controller.setLens($('pov').value,$('viewer').value));
  doc.addEventListener('keydown',e=>{if(e.code==='Space' && !e.repeat && !e.target.closest('input,select,button,textarea,summary,a,[contenteditable]') && controller) {e.preventDefault();controller.state.playing?controller.pause():controller.play();}});
  reduced.addEventListener('change',()=>{clearMedia();if(controller) syncMedia(controller.state);});
  function animate(){controller?.tick();if(controller && !controller.state.playing) syncMedia(controller.state);requestAnimationFrame(animate);}
  load();requestAnimationFrame(animate);
}
if(typeof document !== 'undefined' && document.getElementById('replay-player')) initPlayer();
