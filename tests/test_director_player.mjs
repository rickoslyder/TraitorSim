import test from 'node:test';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
import {clampTime, formatTime, beatTime, frameURL, mediaAt, viewModel, renderTokens, createController, boundedFetch, initPlayer} from '../src/traitorsim/director/web/player.js';

const beats = [0, 10000, 30000, 50000].map((start_ms, i) => ({id: String(i), start_ms, end_ms: [10000,30000,50000,65000][i]}));
const frame = (role = null) => ({time_ms: 0, duration_ms: 65000, pov: 'faithful', scene: 'round-table', title: 'Orientation', message: 'Recorded state', beat: {id:'0', label:'Orientation', status:'authoritative', source_event_ids:[]}, players:[{id:'a', name:'<img src=x onerror=alert(1)>', seat:2, color:'#667766', portrait_token:'AA', status:'alive', role}], tally:null, ballots:null, arrivals:[], unresolved:[], gaps:[], notes:[], source_event_ids:[], target_id:null, revealed_role:null});
const flush = () => new Promise(resolve => setImmediate(resolve));
function harness() {
  let now = 0;
  const requests = [], snapshots = [];
  const controller = createController({duration:65000, beats, now:()=>now, onChange:s=>snapshots.push(s), fetchFrame:(url,{signal})=>new Promise((resolve,reject)=>requests.push({url,signal,resolve,reject}))});
  return {controller, requests, snapshots, clock:n=>{now=n;}};
}
test('fetch boundary bounds manual requests and cancels queued obsolete slices', async () => {
  const calls=[];const fetcher=boundedFetch(async url=>{calls.push({url,time:performance.now()});return url;});
  assert.equal(await fetcher('/first'),' /first'.trim());
  const abort=new AbortController();const stale=fetcher('/obsolete',{signal:abort.signal});abort.abort();await assert.rejects(stale,{name:'AbortError'});
  assert.equal(await fetcher('/latest'),'/latest');assert.deepEqual(calls.map(c=>c.url),['/first','/latest']);assert.ok(calls[1].time-calls[0].time>=249);
});
test('clamping and clock formatting', () => {
  assert.equal(clampTime(-10),0); assert.equal(clampTime(99999),65000); assert.equal(clampTime(NaN),0); assert.equal(clampTime(10.8),10);
  assert.equal(formatTime(65000),'1:05'); assert.equal(formatTime(-1),'0:00'); assert.equal(formatTime(999),'0:00');
});
test('previous/next are strict, repeatable and bounded', () => {
  assert.equal(beatTime(beats,0,-1),0); assert.equal(beatTime(beats,65000,1),65000);
  let t=0; for(const expected of [10000,30000,50000,65000]) { t=beatTime(beats,t,1); assert.equal(t,expected); }
  for(const expected of [50000,30000,10000,0,0]) {t=beatTime(beats,t,-1); assert.equal(t,expected);}
  assert.equal(beatTime(beats,12000,-1),10000); assert.equal(beatTime([],12,1),65000);
});
test('URLs encode lenses and viewer without extra endpoints', () => {
  const url = new URL(frameURL('traitor',123.9,'a &/?雪'),'http://local');
  assert.equal(url.pathname,'/api/frame'); assert.equal(url.searchParams.get('viewer_id'),'a &/?雪'); assert.equal(url.searchParams.get('time_ms'),'123');
  assert.equal(new URL(frameURL('faithful',0),'http://local').searchParams.has('viewer_id'),false);
});
test('view model retains identities and frame-only statuses; text-only token rendering', () => {
  const f=frame(); const vm=viewModel(f); assert.equal(vm.players[0].role,'Role hidden'); assert.equal(vm.players[0].name,f.players[0].name);
  class Element {constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.style={setProperty(){}};} append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=nodes;} set innerHTML(_){throw Error('HTML sink');}}
  const root=new Element('ol'); renderTokens(root,vm,{createElement:tag=>new Element(tag)});
  assert.equal(root.children[0].children[1].textContent,f.players[0].name);
  f.players[0].status='murdered'; const absent=viewModel(f).players[0]; assert.equal(absent.absent,true); assert.equal(absent.seat,2);
  f.players[0].status='unresolved'; assert.equal(viewModel(f).players[0].absent,false);
});
test('turret has no scene identities for any POV and state map restores', () => {
  class Element {constructor(){this.children=[];this.dataset={};this.style={setProperty(){}};} append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=nodes;}}
  const root=new Element(), doc={createElement:()=>new Element()};
  for(const pov of ['faithful','traitor','omniscient']) {
    const f={...frame('traitor'),pov};
    renderTokens(root,viewModel(f),doc);assert.equal(root.children.length,1);
    f.scene='turret';const vm=viewModel(f);
    renderTokens(root,vm,doc);assert.equal(root.children.length,0);
    assert.equal(vm.sceneCaption,'Attendance and dialogue not recorded');
    f.scene='breakfast';const restored=viewModel(f);
    renderTokens(root,restored,doc);assert.equal(root.children.length,1);
    assert.equal(restored.sceneCaption,'State map — not room attendance');
    renderTokens(root,null,doc);assert.equal(root.children.length,0);
  }
});

test('production DOM clears scene on loading/errors and restores outside turret', async t => {
  class Element {
    constructor(){this.children=[];this.dataset={};this.style={setProperty(){}};this.handlers={};this.value='';}
    append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=nodes;}
    get firstChild(){return this.children[0];} addEventListener(k,fn){this.handlers[k]=fn;}
    setAttribute(){} removeAttribute(){} pause(){} load(){}
  }
  const nodes=new Map(), get=id=>{if(!nodes.has(id)) nodes.set(id,new Element());return nodes.get(id);};
  const doc={getElementById:get,createElement:()=>new Element(),addEventListener(){}};
  const requests=[], waiters=[];
  const next=()=>requests.length?Promise.resolve(requests.shift()):new Promise(r=>waiters.push(r));
  t.mock.method(globalThis,'fetch',url=>{
    if(url==='/api/meta') return Promise.resolve({ok:true,json:async()=>({title:'Replay Director',fixture_label:'Synthetic demonstration',duration_ms:65000,players:[],beats,media:[]})});
    return new Promise((resolve,reject)=>{const req={resolve:f=>resolve({ok:true,json:async()=>f}),reject};if(waiters.length) waiters.shift()(req);else requests.push(req);});
  });
  const saved={matchMedia:globalThis.matchMedia,requestAnimationFrame:globalThis.requestAnimationFrame};
  globalThis.matchMedia=()=>({matches:true,addEventListener(){}});
  globalThis.requestAnimationFrame=()=>{};
  t.after(()=>{for(const [key,value] of Object.entries(saved)) {if(value===undefined) delete globalThis[key];else globalThis[key]=value;}});
  initPlayer(doc);
  (await next()).resolve(frame());await flush();
  assert.equal(get('replay-title').textContent,'Replay Director');
  assert.equal(get('fixture').textContent,'Synthetic demonstration');
  assert.equal(get('seats').children.length,1);assert.equal(get('table-diagram').hidden,false);
  const cleared=()=>{assert.equal(get('seats').children.length,0);assert.equal(get('table-diagram').hidden,true);assert.equal(get('scene-title').textContent,'');assert.equal(get('scene-caption').textContent,'No current state map');};
  get('scrub').handlers.input({target:{value:'38000'}});cleared();
  (await next()).resolve({...frame(),scene:'turret'});await flush();
  assert.equal(get('seats').children.length,0);assert.equal(get('table-diagram').hidden,true);
  assert.equal(get('scene-title').textContent,'Attendance and dialogue not recorded');
  assert.equal(get('scene-caption').textContent,'Attendance and dialogue not recorded');
  get('scrub').handlers.input({target:{value:'50000'}});cleared();
  (await next()).reject(Error('private failure'));await flush();cleared();
  get('retry').handlers.click();(await next()).resolve({...frame(),scene:'breakfast'});await flush();
  assert.equal(get('seats').children.length,1);assert.equal(get('table-diagram').hidden,false);
  assert.equal(get('scene-caption').textContent,'State map — not room attendance');
});

test('routine pending refresh retains authorized DOM and one media load; failures and explicit changes clear', async t => {
  class Element {
    constructor(){this.children=[];this.dataset={};this.style={setProperty(){}};this.handlers={};this.value='';this.src='';this.paused=true;this.ended=false;this.readyState=2;this.currentTime=0;this.complete=true;this.calls={load:0,pause:0,remove:0,play:0};}
    append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=nodes;}
    get firstChild(){return this.children[0];} addEventListener(k,fn){this.handlers[k]=fn;}
    setAttribute(){} removeAttribute(k){this.calls.remove++;if(k==='src') this.src='';}
    pause(){this.calls.pause++;this.paused=true;} load(){this.calls.load++;}
    play(){this.calls.play++;this.paused=false;return Promise.resolve();}
  }
  const nodes=new Map(), get=id=>{if(!nodes.has(id)) nodes.set(id,new Element());return nodes.get(id);};
  const doc={getElementById:get,createElement:()=>new Element(),addEventListener(){}};
  const requests=[];let now=0, animate;
  t.mock.method(performance,'now',()=>now);
  const saved={matchMedia:globalThis.matchMedia,requestAnimationFrame:globalThis.requestAnimationFrame};
  globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
  globalThis.requestAnimationFrame=fn=>{animate=fn;};
  t.after(()=>{for(const [key,value] of Object.entries(saved)) {if(value===undefined) delete globalThis[key];else globalThis[key]=value;}});
  t.mock.method(globalThis,'fetch',url=>{
    if(url==='/api/meta') return Promise.resolve({ok:true,json:async()=>({duration_ms:65000,players:[],beats,media:[{scene:'round-table',url:'/media/room.mp4',poster_url:'/media/room.webp',start_ms:0,end_ms:5000}]})});
    return new Promise((resolve,reject)=>requests.push({url,resolve:f=>resolve({ok:true,json:async()=>f}),reject}));
  });
  get('pov').value='faithful';initPlayer(doc);await flush();
  const video=get('atmosphere'), initialLoads=video.calls.load;
  const current=(pov='faithful')=>({...frame('traitor'),pov,source_event_ids:['authorized-source'],notes:['authorized-note']});
  requests.at(-1).resolve(current());await flush();
  // Slot setup includes an empty reset plus exactly one source-bearing load.
  assert.equal(video.calls.load,initialLoads+2);
  get('play').handlers.click();
  const operations={...video.calls}, seat=get('seats').firstChild;
  const retained=()=>{
    assert.equal(get('seats').firstChild,seat,'pending refresh must not replace authorized participants');
    assert.equal(seat.children[3].textContent,'traitor');
    assert.equal(get('table-diagram').hidden,false);
    assert.equal(get('sources').firstChild.textContent,'authorized-source');
    assert.equal(get('notes').firstChild.textContent,'authorized-note');
    assert.equal(get('coverage').textContent.startsWith('Frame at 0:00'),true);
    assert.equal(video.src,'/media/room.mp4');assert.equal(video.hidden,false);
    assert.deepEqual(video.calls,operations,'ordinary polling must not load, pause, play or remove src');
  };
  now=250;video.currentTime=.25;animate();retained();assert.equal(requests.length,2);
  now=500;video.currentTime=.5;animate();retained();assert.equal(requests.length,2,'no overlapping poll');
  requests.at(-1).resolve({...current(),time_ms:250});await flush();
  assert.deepEqual(video.calls,operations,'successful same-slot refresh must reuse media');
  assert.equal(get('seats').children.length,1);
  now=750;video.currentTime=.75;animate();
  const cleared=()=>{
    assert.equal(get('seats').children.length,0);assert.equal(get('table-diagram').hidden,true);
    for(const id of ['sources','notes','tally','ballots','arrivals','unresolved','gaps']) assert.equal(get(id).children.length,0,id);
    for(const id of ['scene-title','state-message','outcome']) assert.equal(get(id).textContent,'',id);
    assert.equal(video.src,'');assert.equal(video.paused,true);assert.equal(video.hidden,true);
    assert.equal(get('poster').src,'');
  };
  requests.at(-1).reject(Error('private failure'));await flush();cleared();
  assert.equal(get('play').textContent,'Play');assert.doesNotMatch(get('error').textContent,/private failure/);
  now+=250;get('retry').handlers.click();requests.at(-1).resolve(current());await flush();
  for(const change of ['lens','viewer','seek']) {
    assert.equal(video.src,'/media/room.mp4');const pauses=video.calls.pause;
    now+=250;
    if(change==='lens') {get('pov').value='omniscient';get('pov').handlers.change();}
    if(change==='viewer') {get('viewer').value='a';get('viewer').handlers.change();}
    if(change==='seek') get('scrub').handlers.input({target:{value:'100'}});
    cleared();assert.ok(video.calls.pause>pauses);assert.equal(get('beat-live').textContent,'');
    requests.at(-1).resolve(current(get('pov').value));await flush();
  }
  // Leave no media deadline active after the harness exits.
  now+=250;get('scrub').handlers.input({target:{value:'65000'}});
  requests.at(-1).resolve({...current('omniscient'),time_ms:65000});await flush();
});

test('POV reset clears synchronously and excludes abort-race stale responses', async () => {
  const h=harness(), c=h.controller; c.setLens('omniscient',''); h.requests[0].resolve({...frame('traitor'),pov:'omniscient'}); await flush(); assert.equal(c.state.frame.players[0].role,'traitor');
  c.setLens('faithful',''); assert.equal(c.state.frame,null); assert.equal(h.requests[0].signal.aborted,true);
  c.setLens('traitor','a'); const old=h.requests[1]; old.resolve(frame('SECRET')); await flush(); assert.equal(c.state.frame,null);
  h.requests[2].resolve({...frame(),pov:'traitor'}); await flush(); assert.equal(c.state.frame.pov,'traitor');
});
test('seeking discards stale errors and responses', async () => {
  const h=harness(); h.controller.seek(100); h.controller.seek(200); h.requests[0].reject(Error('old')); await flush(); assert.equal(h.controller.state.error,null);
  h.requests[1].resolve(frame()); await flush(); assert.ok(h.controller.state.frame);
});
test('network/API errors clear sensitive data and pause, retry works', async () => {
  const h=harness(),c=h.controller; c.seek(0); h.requests[0].resolve(frame('traitor')); await flush(); c.play(); h.clock(250); c.tick();
  const error=Error('private response must not be displayed'); error.status=403; h.requests.at(-1).reject(error); await flush();
  assert.equal(c.state.frame,null); assert.equal(c.state.playing,false); assert.match(c.state.error,/known traitor/i); assert.doesNotMatch(c.state.error,/private response/);
  c.retry(); h.requests.at(-1).resolve(frame()); await flush(); assert.equal(c.state.error,null);
});
test('65-second wall-clock playback, <=4Hz cadence, exact completion and restart', async () => {
  const h=harness(),c=h.controller; c.seek(0); h.requests[0].resolve(frame()); await flush(); c.play();
  for(let t=1;t<=1000;t++){h.clock(t);c.tick(); if(t%250===0) {h.requests.at(-1).resolve(frame());await flush();}} assert.equal(h.requests.length,5);
  h.clock(65001); c.tick(); assert.equal(c.state.time,65000); assert.equal(c.state.playing,false);
  c.restart(); assert.equal(c.state.time,0); assert.equal(c.state.frame,null); assert.equal(c.state.playing,false); assert.equal(c.state.error,null);
});
test('slow response is not starved by playback ticks', async () => {
  const h=harness(),c=h.controller;c.seek(0);c.play();
  for(let t=250;t<3000;t+=250){h.clock(t);c.tick();}
  assert.equal(h.requests.length,1);assert.equal(h.requests[0].signal.aborted,false);
  h.requests[0].resolve(frame());await flush();h.clock(3000);c.tick();assert.equal(h.requests.length,2);
  c.dispose();
});
test('repeated viewer changes never mix same-POV responses', async () => {
  const h=harness(),c=h.controller;c.setLens('faithful','a');c.setLens('faithful','b');c.setLens('faithful','c');
  h.requests[2].resolve({...frame(),message:'latest'});await flush();
  h.requests[0].resolve({...frame(),message:'stale a'});h.requests[1].resolve({...frame(),message:'stale b'});await flush();
  assert.equal(c.state.frame.message,'latest');assert.equal(c.state.viewer,'c');
});
test('network and malformed frame failures pause and can never retain last good state', async () => {
  for(const result of ['network','malformed']) {
    const h=harness(),c=h.controller;c.seek(0);h.requests[0].resolve(frame('traitor'));await flush();c.play();h.clock(250);c.tick();
    if(result==='network') h.requests[1].reject(Error('sensitive server detail')); else h.requests[1].resolve({pov:'faithful'});
    await flush();assert.equal(c.state.playing,false);assert.equal(c.state.frame,null);assert.match(c.state.error,/retry/i);assert.doesNotMatch(c.state.error,/sensitive/);
  }
});
test('status changes preserve deterministic token position and identity color', () => {
  const positions = vm => {const result=[];const doc={createElement:()=>({style:{setProperty:(k,v)=>result.push([k,v])},dataset:{},append(){}})};renderTokens({replaceChildren(){},append(){}},vm,doc);return result;};
  const f=frame();const before=positions(viewModel(f));f.players[0].status='banished';assert.deepEqual(positions(viewModel(f)),before);
  f.players[0].color='url(https://bad)';assert.equal(viewModel(f).players[0].color,'#71877c');
});
test('six-token compact desktop geometry retains all labels inside stage', () => {
  // Analytic CSS box check, not browser pixel evidence. Default 16px root.
  const css=readFileSync(new URL('../src/traitorsim/director/web/style.css',import.meta.url),'utf8');
  assert.ok(css.includes('@media(min-width:601px){.stage{min-height:460px}.seat{margin:0}.portrait{width:40px;height:40px}'));
  assert.ok(css.includes('line-height:1.25'));
  assert.ok(css.includes('min-height:44px'));
  assert.ok(css.includes('.stage{padding-top:260px}'));
  const f=frame(); f.players=['Ada','Bo','Cy','Dee','Eli','Flo'].map((name,i)=>({...f.players[0],id:String(i),seat:i+1,name}));
  const nodes=[];
  const doc={createElement:()=>({children:[],dataset:{},values:{},style:{setProperty(k,v){this.owner.values[k]=v;}},append(...children){this.children.push(...children);}})};
  const make=doc.createElement;doc.createElement=()=>{const n=make();n.style.owner=n;return n;};
  renderTokens({replaceChildren(){},append(n){nodes.push(n);}},viewModel(f),doc);
  assert.equal(nodes.length,6);
  const height=40+6+(.8*16*1.25)+2*(.7*16*1.25+3);
  for(const [i,n] of nodes.entries()) {
    const angle=i/6*Math.PI*2-Math.PI/2;
    assert.equal(n.values['--x'],`${50+40*Math.cos(angle)}%`);
    assert.equal(n.values['--y'],`${50+39*Math.sin(angle)}%`);
    const y=parseFloat(n.values['--y'])/100*458;
    assert.ok(y-height/2>=0 && y+height/2<=458);
    for(const width of [1344,800,558]) {const x=parseFloat(n.values['--x'])/100*width;assert.ok(x-56>=0 && x+56<=width);}
    assert.equal(n.children.length,4);assert.equal(n.children[1].textContent,f.players[i].name);
  }
});

test('pause accounts for elapsed time without jumping on resume', () => {
  const h=harness(),c=h.controller; c.play(); h.clock(1234);c.pause();assert.equal(c.state.time,1234);h.clock(9000);c.play();h.clock(9500);c.tick();assert.equal(c.state.time,1734);
});
test('media has only three non-overlapping own 5-second slots; no looping', () => {
  const clips=[0,10000,20000,30000].map(start_ms=>({scene:'turret',url:'/media/room.mp4',poster_url:'/media/room.webp',start_ms,end_ms:start_ms+7000}));
  assert.equal(mediaAt(clips,4999,'turret').offset,4.999); assert.equal(mediaAt(clips,5000,'turret'),null);
  assert.equal(mediaAt(clips,10000,'breakfast'),null); assert.equal(mediaAt(clips,30000,'turret'),null);
  assert.equal(mediaAt(clips,10000,'turret').loop,false); assert.equal(mediaAt(clips,10000,'turret',true).autoplay,false);
  assert.equal(mediaAt([{...clips[0],url:'https://external/video'}],0,'turret'),null);
});
