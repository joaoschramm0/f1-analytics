(() => {
  'use strict';
  const svgNS = 'http://www.w3.org/2000/svg';
  const number = v => v == null || v === '' || !Number.isFinite(+v) ? null : +v;
  const clamp = (v, max) => Math.min(max, Math.max(0, v));
  const clock = s => [Math.floor(s / 60), Math.floor(s % 60)].map(n => String(n).padStart(2, '0')).join(':');
  const dash = '—';

  function node(tag, cls, parent, value) {
    const el = document.createElement(tag);
    if (cls) el.className = 'lc-' + cls;
    if (value != null) el.textContent = value;
    parent.append(el);
    return el;
  }

  function svg(parent, tag, attrs, value) {
    const el = document.createElementNS(svgNS, tag);
    for (const [key, val] of Object.entries(attrs)) el.setAttribute(key, val);
    if (value != null) el.textContent = value;
    parent.append(el);
    return el;
  }

  function upper(rows, value, key) {
    let lo = 0, hi = rows.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (key(rows[mid]) <= value) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  function mount(containerEl, host) {
    const meta = host.meta || {};
    const drivers = (meta.drivers || []).map(d => ({...d, number: Number(d.number ?? d.driverNumber ?? d.driver)}));
    const ids = drivers.map(d => d.number);
    const duration = Math.max(0, number(meta.durationS) || 0);
    const total = Math.max(1, Math.floor(number(meta.totalLaps) || 1));
    const track = host.track || [], fractions = host.fractions || [];
    const root = node('section', 'cabine', containerEl);
    if (host.slots?.map) root.remove();
    let a = ids.includes(+host.initialDriverA) ? +host.initialDriverA : ids[0];
    let b = ids.find(id => id !== a);
    if (ids.includes(+host.initialDriverB) && +host.initialDriverB !== a) b = +host.initialDriverB;
    let raw = 0, delay = 0, rate = 1, running = false, dead = false;
    let frame = 0, last = 0, lastTick = -Infinity;
    let labelMode = 'focus', followCam = false, modalOpen = false;
    const trackCenter = (() => {
      if (!track.length) return { cx: 90, cy: 90 };
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const [x, y] of track) {
        if (x < minX) minX = x; if (x > maxX) maxX = x;
        if (y < minY) minY = y; if (y > maxY) maxY = y;
      }
      return { cx: (minX + maxX) / 2, cy: (minY + maxY) / 2 };
    })();
    const overview = {x: trackCenter.cx - 112, y: trackCenter.cy - 112, w: 224, h: 224};
    const vb = {...overview};
    const display = () => Math.max(0, raw - delay);

    function relative(v) {
      if (number(v) !== null) return +v;
      const seconds = (Date.parse(v) - Date.parse(meta.tStart)) / 1000;
      return Number.isFinite(seconds) ? seconds : null;
    }

    const lapNumber = r => number(r.lap ?? r.lapNum ?? r.lapNumber ?? r.number);
    const lapTime = r => number(r.durationS ?? r.duration ?? r.lapDuration ?? r.time);
    const laps = new Map(), stints = new Map(), starts = new Map([[1, 0]]);
    function forDriver(data, id) {
      return Array.isArray(data) ? data.filter(r => +(r.driver ?? r.driverNumber) === id) : data?.[id] || [];
    }
    for (const d of drivers) {
      const rows = forDriver(meta.laps, d.number);
      const list = (rows.length ? rows : d.laps || []).map(r => {
        const start = relative(r.startS ?? r.tS ?? r.tStart ?? r.dateStart);
        const end = relative(r.endS) ?? (start != null && lapTime(r) > 0 ? start + lapTime(r) : null);
        const n = lapNumber(r);
        if (n > 1 && start != null) starts.set(n, Math.min(start, starts.get(n) ?? Infinity));
        return {...r, n, start, end};
      }).sort((x,y) => x.n - y.n);
      laps.set(d.number, list);
      stints.set(d.number, forDriver(meta.stints, d.number));
    }
    const timeline = Array.from(starts, ([lap, t]) => ({lap, t})).sort((x,y) => x.t-y.t);
    const weather = (meta.weather || []).map(r => ({...r, t: relative(r.tS ?? r.t ?? r.recordedAt)}))
      .filter(r => r.t != null).sort((x,y) => x.t-y.t);
    const leaders = [];
    for (const p of meta.positions || []) {
      if (+p.position === 1) {
        const t = relative(p.tS ?? p.t ?? p.recordedAt);
        const drv = number(p.driver ?? p.driverNumber);
        if (t != null && drv != null) leaders.push({ t, driver: drv });
      }
    }
    leaders.sort((x, y) => x.t - y.t);

    const bar = node('div', 'bar', root);
    bar.hidden = Boolean(host.hideControls);
    const timing = node('div', 'timing', bar);
    node('strong', 'badge', timing, 'LIVE · SIMULATION');
    const timer = node('strong', 'timer', timing), lapRead = node('span', 'lap', timing);
    const status = node('span', 'status', timing);
    status.setAttribute('role', 'status');
    const controls = node('div', 'controls', bar);
    const play = node('button', 'play', controls, 'Play');
    play.type = 'button';
    function field(parent, label, tag, cls) {
      const wrap = node('label', 'field', parent);
      node('span', '', wrap, label);
      return node(tag, cls, wrap);
    }
    function option(el, value, label) {
      const opt = node('option', '', el, label);
      opt.value = value;
      return opt;
    }
    const speed = field(controls, 'Speed', 'select');
    for (const n of [1,2,4,10]) option(speed, n, n + '×');
    const goto = field(controls, 'Jump to lap', 'select');
    for (let n=1; n<=total; n++) option(goto, n, 'L' + n).disabled = !starts.has(n);
    const pickA = field(controls, 'Driver A', 'select', 'pick-a');
    const pickB = field(controls, 'Rival B', 'select', 'pick-b');
    for (const d of drivers) {
      for (const pick of [pickA,pickB]) option(pick, d.number, d.number + ' · ' + (d.acronym || d.name || ''));
    }
    const sliders = node('div', 'sliders', bar);
    function range(label, max, step) {
      const el = field(sliders, label, 'input');
      Object.assign(el, {type:'range', min:0, max, step, value:0});
      return el;
    }
    const scrub = range('Feed timeline', duration, 0.1);
    const delaySlider = range('TV Delay', 60, 1);
    const sync = node('output', 'sync', sliders);
    const body = host.slots?.map && host.slots?.cockpit ? null : node('div', 'body', root);
    const mapParent = host.slots?.map || body;
    const cockpitParent = host.slots?.cockpit || body;
    if (host.slots?.map) host.slots.map.classList.add('lc-cabine', 'lc-slot-host');
    if (host.slots?.cockpit) host.slots.cockpit.classList.add('lc-cabine', 'lc-slot-host');

    const mapPanel = node('section', 'panel lc-map-panel', mapParent);
    const mapHead = node('div', 'map-head', mapPanel);
    const mapTitleWrap = node('div', 'map-title-wrap', mapHead);
    node('h3', 'title', mapTitleWrap, 'Live track map');
    if (host.hideControls) mapTitleWrap.append(status);
    const mapTools = node('div', 'map-tools', mapHead);
    const btnLabels = node('button', 'tool-btn', mapTools, 'Labels: Selected');
    btnLabels.type = 'button';
    btnLabels.setAttribute('aria-pressed', 'false');
    const btnFollow = node('button', 'tool-btn', mapTools, 'Follow');
    btnFollow.type = 'button';
    btnFollow.setAttribute('aria-pressed', 'false');
    const btnExpand3D = node('button', 'tool-btn lc-btn-3d', mapTools, 'Expand 3D');
    btnExpand3D.type = 'button';

    const map = svg(mapPanel, 'svg', {class:'lc-map', viewBox:[vb.x,vb.y,vb.w,vb.h].join(' '), 'aria-label':'Circuit and car positions'});
    const ptsStr = track.map(p => p.join(',')).join(' ');
    svg(map, 'polygon', {points: ptsStr, class:'lc-track-casing'});
    svg(map, 'polygon', {points: ptsStr, class:'lc-track-asphalt'});

    function point(f) {
      if (!track.length) return [0,0];
      const i = upper(fractions, f, x=>x);
      if (!i) return track[0];
      const x = track[i-1], y = track[i % track.length];
      const t = clamp((f-fractions[i-1])/((fractions[i] ?? 1)-fractions[i-1] || 1),1);
      return [x[0]+(y[0]-x[0])*t, x[1]+(y[1]-x[1])*t];
    }

    // Sector color overlay arcs (S1 red, S2 cyan, S3 yellow)
    const sectorDefs = [
      { from: 0, to: 0.333, color: '#ff4942' },
      { from: 0.333, to: 0.666, color: '#38bdf8' },
      { from: 0.666, to: 1.0, color: '#ffd60a' }
    ];
    const sectorPaths = [];
    if (track.length >= 3 && fractions.length === track.length) {
      for (const sec of sectorDefs) {
        const vertices = [];
        const add = (f, [x, y]) => vertices.push({f, x, y});
        add(sec.from, point(sec.from));
        for (let idx = 0; idx < track.length; idx++) {
          if (fractions[idx] > sec.from && fractions[idx] < sec.to) add(fractions[idx], track[idx]);
        }
        add(sec.to, sec.to === 1 ? track[0] : point(sec.to));
        sectorPaths.push({color: sec.color, vertices});
        const points = vertices.map(p => p.x + ',' + p.y).join(' ');
        svg(map, 'polyline', {points, class:'lc-sector-edge'});
        svg(map, 'polyline', {points, fill:'none', stroke:sec.color, 'stroke-width':1.45,
          'stroke-linecap':'round', 'stroke-linejoin':'round'});
      }
      // Start/Finish perpendicular line at track[0]
      const p0 = track[0], p1 = track[1] || track[0];
      const dx = p1[0] - p0[0], dy = p1[1] - p0[1];
      const len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len, ny = dx / len;
      svg(map, 'line', {
        x1: (p0[0] - nx * 4.2).toFixed(2), y1: (p0[1] - ny * 4.2).toFixed(2),
        x2: (p0[0] + nx * 4.2).toFixed(2), y2: (p0[1] + ny * 4.2).toFixed(2),
        stroke: '#f7f6f5', 'stroke-width': 1.5, 'stroke-linecap': 'round'
      });
      svg(map, 'text', {
        x: (p0[0] + nx * 8.2).toFixed(2), y: (p0[1] + ny * 8.2 + 1.5).toFixed(2),
        class: 'lc-sf-tag'
      }, 'SF');
    }

    for (const [n,f] of host.corners || []) {
      const [x,y] = point(f);
      svg(map,'text',{x:x+(x<88?-7:7), y:y+(y<85?-5:8), class:'lc-corner'},n);
    }
    const wind = svg(map,'g',{transform:'translate('+(vb.x+207)+' '+(vb.y+16)+')', class:'lc-wind'});
    const arrow = svg(wind,'path',{d:'M0 5V-5M-3 -2L0 -5L3 -2'});
    const windText = svg(wind,'title',{},'Wind');
    const markers = new Map();
    for (const d of drivers) {
      const g = svg(map,'g',{class:'lc-car', tabindex:0, role:'button', 'aria-label':'Select '+(d.name || d.acronym || d.number), visibility:'hidden'});
      svg(g,'circle',{r:5.4,class:'lc-halo'});
      const color = String(d.teamColour || '').replace(/^#/,'');
      svg(g,'circle',{r:2.8,fill:/^[a-f\d]{6}$/i.test(color)?'#'+color:'#b3b1b5',class:'lc-dot'});
      svg(g,'text',{x:4.3,y:1.6},d.acronym || d.number);
      const select = e => pickDriver(d.number, e.shiftKey);
      g.addEventListener('click',select);
      g.addEventListener('keydown',e => { if (['Enter',' '].includes(e.key)) { e.preventDefault(); select(e); } });
      markers.set(d.number,g);
    }

    const mapFoot = node('div', 'map-foot', mapPanel);
    const secLeg = node('div', 'map-sectors-legend', mapFoot);
    secLeg.title = 'Approximate sector boundaries by distance';
    for (const [lbl, col] of [['S1', '#ff4942'], ['S2', '#38bdf8'], ['S3', '#ffd60a']]) {
      const sp = node('span', 'sec-leg-item', secLeg, lbl);
      sp.style.setProperty('--sec-col', col);
    }
    node('small', 'map-hint', mapFoot, 'Click to select Driver A · Shift-click to select Rival B');

    const cockpit = node('section','panel lc-cockpit-panel',cockpitParent);
    node('h3','title',cockpit,'Dual cockpit');
    const pair = node('div','pair',cockpit);
    function card(role, label) {
      const el = node('article','card',pair);
      el.dataset.role = role;
      node('small','role',el,label);
      const name = node('h4','name',el);
      const velocity = node('strong','velocity',el);
      node('small','unit',el,' km/h');
      const diff = node('div','diff',el);
      function metric(label,max) {
        const row = node('div','metric',el);
        node('span','',row,label);
        const value = node('b','',row);
        const meter = max ? node('progress','meter',row) : null;
        if (meter) { meter.max=max; meter.setAttribute('aria-label',label); }
        return (v, suffix='') => {
          value.textContent = v == null ? dash : (typeof v === 'number' ? v.toLocaleString('en-US') : v) + suffix;
          if (meter) meter.value = number(v) || 0;
        };
      }
      return {name, velocity, diff, gear:metric('Gear'), rpm:metric('RPM',15000),
        throttle:metric('Throttle',100), brake:metric('Brake'), tyre:metric('Tyre')};
    }
    const cards = [card('a','Driver A'),card('b','Rival B')];
    node('h4','sector-title',cockpit,'Sector comparison');
    const comparison = node('div','comparison',cockpit);
    const table = node('table','sectors',cockpit);
    const head = node('tr','',node('thead','',table));
    for (const label of ['Sector','Driver A','Rival B','Δ A − B']) node('th','',head,label);
    const tbody=node('tbody','',table);
    const sectorRows=[1,2,3].map(n=>{
      const tr=node('tr','',tbody);
      node('th','',tr,'S'+n);
      return [0,1,2].map(()=>node('td','',tr));
    });

    const cache = new Map();
    const positionCache = new Map();
    const keyAt = t => Math.floor(Math.min(t,Math.max(0,duration-0.000001))/60)*60;
    function request(key) {
      if (key<0 || key>=duration || dead) return;
      const old=cache.get(key);
      if (old && (!old.retry || performance.now()<old.retry)) return;
      const entry={};
      cache.set(key,entry);
      Promise.resolve().then(()=>{
        if (!dead && cache.get(key)===entry) return host.fetchWindow(key,Math.min(duration,key+60));
      }).then(data=>{
        if (dead || cache.get(key)!==entry) return;
        if (!data?.cars) throw new Error('No telemetry in this window');
        entry.cars=data.cars;
        positionCache.clear();
        if (!running) render(performance.now(),true);
      }).catch(()=>{
        if (dead || cache.get(key)!==entry) return;
        entry.retry=performance.now()+2000;
        if (key===keyAt(display())) {
          status.textContent='Telemetry unavailable · retrying';
          entry.timer=setTimeout(()=>{
            if (dead || cache.get(key)!==entry || key!==keyAt(display())) return;
            cache.delete(key);
            request(key);
          },2000);
        }
      });
    }

    function windows(t) {
      const key=keyAt(t);
      for (const [k,entry] of cache) if (Math.abs(k-key)>60) {
        clearTimeout(entry.timer);
        cache.delete(k);
        positionCache.clear();
      }
      request(key);
      if (key+60-t<15) request(key+60);
      if (key && t-key<=6.5) request(key-60);
      return key;
    }

    const stamp = row => row[0];
    function circularStep(from, to) {
      const step = to - from;
      if (step < -0.5) return step + 1;
      if (step > 0.5) return step - 1;
      return step;
    }

    // Index valid fixes once per set of loaded windows. Keep the original rows
    // for telemetry, including rows whose GPS fix is missing or implausible.
    function positionsFor(id) {
      if (positionCache.has(id)) return positionCache.get(id);
      const fixes = [];
      for (const key of [...cache.keys()].sort((a, b) => a - b)) {
        for (const row of cache.get(key).cars?.[id] || []) {
          if (number(row[1]) === null || row[0] === fixes.at(-1)?.[0]) continue;
          fixes.push(row);
        }
      }
      const positions = fixes.filter(([t, pos], i) => {
        const before = fixes[i - 1], after = fixes[i + 1];
        const jumpsIn = before && t - before[0] <= 1.5 && Math.abs(circularStep(before[1], pos)) > 0.08;
        const jumpsOut = after && after[0] - t <= 1.5 && Math.abs(circularStep(pos, after[1])) > 0.08;
        if (jumpsIn && jumpsOut) return Math.abs(circularStep(before[1], after[1])) > 0.08;
        // Wait for a neighboring window before showing a suspicious edge fix.
        if (jumpsIn && !after && !cache.get(keyAt(Math.min(duration, t + 1.5)))?.cars) return false;
        if (jumpsOut && !before && !cache.get(keyAt(Math.max(0, t - 1.5)))?.cars) return false;
        return true;
      });
      positionCache.set(id, positions);
      return positions;
    }

    function trackPosition(left, right, t) {
      if (!left) return number(right?.[1]);
      const pos = Number(left[1]);
      if (!right) return pos;
      const elapsed = right[0] - left[0];
      if (elapsed <= 0 || elapsed > 5) return pos;
      const step = circularStep(pos, right[1]);
      if (elapsed <= 1.5 && Math.abs(step) > 0.08) return pos;
      return (pos + step * (t - left[0]) / elapsed + 1) % 1;
    }

    function sample(id, t, key) {
      const rows = cache.get(key)?.cars?.[id] || [];
      const i = upper(rows, t, stamp);
      const prev = cache.get(key - 60)?.cars?.[id];
      const latest = rows[i - 1] ?? prev?.at(-1);
      if (!latest || t - latest[0] > 5) return null;

      const fixes = positionsFor(id);
      const split = upper(fixes, t, stamp);
      const left = fixes[split - 1], right = fixes[split];
      const posLeft = left && t - left[0] <= 5 ? left : null;
      const posRight = right && right[0] - t <= 5 ? right : null;
      return {trackPos: trackPosition(posLeft, posRight, t), speed: number(latest[2]), gear: number(latest[3]),
        throttle: number(latest[4]), brake: number(latest[5]), rpm: number(latest[6]), lap: number(latest[7])};
    }

    function updateCockpit(state,t) {
      const completed=[];
      [a,b].forEach((id,i)=>{
        const car=state[id], rival=state[i ? a : b], c=cards[i];
        const driver=drivers.find(d=>d.number===id);
        c.name.textContent=driver?.acronym || driver?.name || dash;
        c.velocity.textContent=car?.speed==null ? dash : Math.round(car.speed);
        const delta=car?.speed!=null && rival?.speed!=null ? Math.round(car.speed-rival.speed) : null;
        c.diff.textContent=delta==null ? dash : (delta>0?'+':'')+delta+' km/h';
        c.gear(car?.gear); c.rpm(car?.rpm); c.throttle(car?.throttle,'%');
        c.brake(car?.brake==null ? null : car.brake ? 'Applied' : 'Released');
        const stint=stints.get(id)?.find(s=>car?.lap!=null && car.lap>=s.lapStart && (s.lapEnd==null || car.lap<=s.lapEnd));
        const age=number(stint?.tyreAge ?? stint?.tyreAgeAtStart);
        c.tyre(stint?.compound ? stint.compound[0].toUpperCase()+stint.compound.slice(1).toLowerCase()+(age!=null?' · '+(age+car.lap-stint.lapStart)+' L':'') : null);
        const list=laps.get(id) || [];
        completed.push(list.findLast(l=>l.end!=null ? l.end<=t : car?.lap!=null && l.n<car.lap));
      });
      comparison.textContent='Last completed lap · A '+(completed[0]?.n ?? dash)+' / B '+(completed[1]?.n ?? dash);
      sectorRows.forEach(([cellA,cellB,diff],i)=>{
        const times=completed.map(l=>number(l?.sectors?.[i] ?? l?.['s'+(i+1)]));
        [cellA,cellB].forEach((el,j)=>el.textContent=times[j]>0 ? times[j].toFixed(3)+'s' : dash);
        const delta=times.every(v=>v>0) ? Math.round((times[0]-times[1])*1000)/1000 : null;
        diff.textContent=delta==null ? dash : (delta>0?'+':'')+delta.toFixed(3)+'s';
        diff.className=delta<0?'lc-gain':delta>0?'lc-loss':'';
      });
    }

    // --- 3D Expanded Modal (Canvas 3D perspective) ---
    const modal = node('div', '3d-modal', document.body);
    modal.hidden = true;
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', '3D track map · ' + (host.circuitName || 'Circuit'));

    const canvas3d = node('canvas', '3d-canvas', modal);
    const ctx3d = canvas3d.getContext('2d');
    const hudTL = node('div', '3d-hud lc-3d-hud-tl', modal);
    node('span', 'badge', hudTL, (host.circuitName || 'CIRCUIT').toUpperCase() + ' 3D · LIVE');
    const hudClock = node('strong', '3d-clock', hudTL, '00:00 · L1/' + total);
    const hudPlay = node('button', '3d-btn lc-3d-play', hudTL, 'Play');
    hudPlay.type = 'button';
    const hudSpeed = node('select', '3d-select', hudTL);
    hudSpeed.setAttribute('aria-label', '3D playback speed');
    for (const n of [1, 2, 4, 10]) option(hudSpeed, n, n + '×');

    const hudTR = node('div', '3d-hud lc-3d-hud-tr', modal);
    const camButtons = {};
    for (const [mode, label] of [['free', 'Free camera'], ['follow', 'Follow A'], ['top', '2D overhead']]) {
      const btn = node('button', '3d-btn', hudTR, label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', String(mode === 'free'));
      btn.addEventListener('click', () => setCamMode(mode));
      camButtons[mode] = btn;
    }
    const hudLabels = node('button', '3d-btn', hudTR, 'Labels: Selected');
    hudLabels.type = 'button';
    const hudReset = node('button', '3d-btn', hudTR, 'Reset');
    hudReset.type = 'button';
    const hudClose = node('button', '3d-btn lc-3d-close', hudTR, 'Close (Esc)');
    hudClose.type = 'button';

    const hudBL = node('div', '3d-hud lc-3d-hud-bl', modal);
    const hudDuel = node('div', '3d-duel', hudBL, '—');
    node('small', '3d-tip', hudBL, 'Drag to rotate · Scroll to zoom · Double-click to reset · Esc to close');

    const cam = { yaw: -0.45, pitch: 0.92, zoom: 1.15, targetX: 0, targetY: 0, mode: 'free' };
    const elevation = f => Math.sin(f * Math.PI * 4) * 1.6 + Math.cos(f * Math.PI * 2) * 1.1;
    const track3D = track.map(([px, py], i) => {
      const f = fractions[i] ?? (i / Math.max(1, track.length));
      // Subtle architectural elevation curve so the 3D circuit silhouette pops cleanly
      const z = elevation(f);
      return { x: px - trackCenter.cx, y: py - trackCenter.cy, z, f };
    });
    const corners3D = (host.corners || []).map(([n, f]) => {
      const [px, py] = point(f);
      const z = elevation(f);
      return { n, x: px - trackCenter.cx, y: py - trackCenter.cy, z };
    });
    const trails = new Map();
    let lastTrailTime = -1;

    function sync3DSize() {
      const rect = modal.getBoundingClientRect();
      if (!rect.width || !rect.height) return false;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const nextW = Math.round(rect.width * dpr);
      const nextH = Math.round(rect.height * dpr);
      if (canvas3d.width === nextW && canvas3d.height === nextH) return false;
      canvas3d.width = nextW;
      canvas3d.height = nextH;
      return true;
    }
    const resize3D = typeof ResizeObserver === 'function' ? new ResizeObserver(() => {
      if (modalOpen && sync3DSize() && !running) render(performance.now(), true);
    }) : null;
    resize3D?.observe(modal);

    function setCamMode(mode) {
      cam.mode = mode;
      for (const [m, btn] of Object.entries(camButtons)) btn.setAttribute('aria-pressed', String(m === mode));
      if (mode === 'top') { cam.pitch = 0.06; cam.yaw = 0; cam.targetX = 0; cam.targetY = 0; cam.zoom = 1.05; }
      else if (mode === 'free') { cam.pitch = 0.92; cam.targetX = 0; cam.targetY = 0; }
      else if (mode === 'follow') { cam.pitch = 0.98; cam.zoom = Math.max(cam.zoom, 1.85); }
      if (!running) render(performance.now(), true);
    }

    function resetCamera() {
      cam.yaw = -0.45; cam.pitch = 0.92; cam.zoom = 1.15; cam.targetX = 0; cam.targetY = 0;
      setCamMode('free');
    }

    function toggleLabels() {
      labelMode = labelMode === 'focus' ? 'all' : 'focus';
      const txt = labelMode === 'all' ? 'Labels: All' : 'Labels: Selected';
      btnLabels.textContent = txt;
      hudLabels.textContent = txt;
      btnLabels.setAttribute('aria-pressed', String(labelMode === 'all'));
      hudLabels.setAttribute('aria-pressed', String(labelMode === 'all'));
      map.classList.toggle('lc-labels-all', labelMode === 'all');
      if (!running) render(performance.now(), true);
    }

    function openModal3D() {
      if (modalOpen) return;
      modalOpen = true;
      host.on3DChanged?.(true);
      modal.hidden = false;
      sync3DSize();
      hudSpeed.value = String(rate);
      render(performance.now(), true);
    }
    function closeModal3D() {
      if (!modalOpen) return;
      modalOpen = false;
      host.on3DChanged?.(false);
      modal.hidden = true;
    }

    btnLabels.addEventListener('click', toggleLabels);
    hudLabels.addEventListener('click', toggleLabels);
    btnFollow.addEventListener('click', () => {
      followCam = !followCam;
      btnFollow.setAttribute('aria-pressed', String(followCam));
      if (!running) render(performance.now(), true);
    });
    btnExpand3D.addEventListener('click', openModal3D);
    hudClose.addEventListener('click', closeModal3D);
    hudReset.addEventListener('click', resetCamera);
    hudPlay.addEventListener('click', () => togglePlay());
    hudSpeed.addEventListener('change', () => setRate(+hudSpeed.value));
    const onEsc = e => { if (e.key === 'Escape' && modalOpen) closeModal3D(); };
    document.addEventListener('keydown', onEsc);

    let dragState = null, projectedHits = [];
    canvas3d.addEventListener('pointerdown', e => {
      canvas3d.setPointerCapture(e.pointerId);
      dragState = { x: e.clientX, y: e.clientY, yaw: cam.yaw, pitch: cam.pitch, moved: false };
    });
    canvas3d.addEventListener('pointermove', e => {
      if (!dragState) return;
      const dx = e.clientX - dragState.x, dy = e.clientY - dragState.y;
      if (Math.hypot(dx, dy) > 4) dragState.moved = true;
      cam.yaw = dragState.yaw + dx * 0.0065;
      cam.pitch = Math.max(0.06, Math.min(1.42, dragState.pitch + dy * 0.0055));
      if (cam.mode === 'top' && dragState.moved) {
        cam.mode = 'free';
        for (const [m, btn] of Object.entries(camButtons)) btn.setAttribute('aria-pressed', String(m === 'free'));
      }
      if (!running) render(performance.now(), true);
    });
    canvas3d.addEventListener('pointerup', e => {
      if (dragState && !dragState.moved) {
        const rect = canvas3d.getBoundingClientRect();
        const cx = e.clientX - rect.left, cy = e.clientY - rect.top;
        let hit = null, bestD = 22;
        for (const h of projectedHits) {
          const d = Math.hypot(h.sx - cx, h.sy - cy);
          if (d < bestD) { bestD = d; hit = h.id; }
        }
        if (hit != null) pickDriver(hit, e.shiftKey);
      }
      dragState = null;
    });
    canvas3d.addEventListener('wheel', e => {
      e.preventDefault();
      cam.zoom = Math.max(0.55, Math.min(4.2, cam.zoom * (e.deltaY > 0 ? 0.91 : 1.1)));
      if (!running) render(performance.now(), true);
    }, { passive: false });
    canvas3d.addEventListener('dblclick', resetCamera);

    function project3D(px, py, pz, w, h) {
      const dx = px - cam.targetX, dy = py - cam.targetY;
      const cosY = Math.cos(cam.yaw), sinY = Math.sin(cam.yaw);
      const rx = dx * cosY - dy * sinY;
      const ry = dx * sinY + dy * cosY;
      const cosP = Math.cos(cam.pitch), sinP = Math.sin(cam.pitch);
      const tiltY = ry * cosP - pz * sinP;
      const depth = ry * sinP + pz * cosP;
      const dist = 360;
      const persp = dist / Math.max(110, dist + depth * 0.65);
      const scale = (Math.min(w, h) / 235) * cam.zoom * persp;
      return { sx: w * 0.5 + rx * scale, sy: h * 0.52 + tiltY * scale, depth, scale };
    }

    function draw3DScene(carPositions, state, t, leaderId, currentLap) {
      if (!ctx3d || !canvas3d.width || !canvas3d.height) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = canvas3d.width / dpr, h = canvas3d.height / dpr;
      ctx3d.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx3d.clearRect(0, 0, w, h);

      // Update camera target smoothly in follow mode
      const carA = carPositions.find(c => c.id === a);
      const txTarget = cam.mode === 'follow' && carA ? carA.x : 0;
      const tyTarget = cam.mode === 'follow' && carA ? carA.y : 0;
      cam.targetX += (txTarget - cam.targetX) * 0.16;
      cam.targetY += (tyTarget - cam.targetY) * 0.16;

      // 1. Subtle ground grid at z = -10
      ctx3d.strokeStyle = 'rgba(255, 255, 255, 0.05)';
      ctx3d.lineWidth = 1;
      for (let g = -120; g <= 120; g += 30) {
        const a1 = project3D(g, -120, -10, w, h), a2 = project3D(g, 120, -10, w, h);
        ctx3d.beginPath(); ctx3d.moveTo(a1.sx, a1.sy); ctx3d.lineTo(a2.sx, a2.sy); ctx3d.stroke();
        const b1 = project3D(-120, g, -10, w, h), b2 = project3D(120, g, -10, w, h);
        ctx3d.beginPath(); ctx3d.moveTo(b1.sx, b1.sy); ctx3d.lineTo(b2.sx, b2.sy); ctx3d.stroke();
      }

      if (track3D.length >= 2) {
        const traceLoop = (zOffset, stroke, width) => {
          ctx3d.beginPath();
          track3D.forEach((pt, idx) => {
            const p = project3D(pt.x, pt.y, pt.z + zOffset, w, h);
            if (idx === 0) ctx3d.moveTo(p.sx, p.sy); else ctx3d.lineTo(p.sx, p.sy);
          });
          ctx3d.closePath();
          ctx3d.strokeStyle = stroke;
          ctx3d.lineWidth = width;
          ctx3d.lineJoin = 'round';
          ctx3d.stroke();
        };
        // Shadow, extruded base, outer casing, asphalt
        traceLoop(-9.5, 'rgba(0,0,0,0.55)', Math.max(4, 10 * cam.zoom));
        traceLoop(-3.2, '#282832', Math.max(3.5, 8.2 * cam.zoom));
        traceLoop(0, '#3e3e48', Math.max(3, 7.0 * cam.zoom));
        traceLoop(0.2, '#16161b', Math.max(2, 4.6 * cam.zoom));

        // Sector centerlines
        for (const sec of sectorPaths) {
          ctx3d.beginPath();
          sec.vertices.forEach(({x, y, f}, i) => {
            const p = project3D(x - trackCenter.cx, y - trackCenter.cy, elevation(f) + 0.5, w, h);
            if (i === 0) ctx3d.moveTo(p.sx, p.sy);
            else ctx3d.lineTo(p.sx, p.sy);
          });
          ctx3d.strokeStyle = '#16161b';
          ctx3d.lineWidth = Math.max(3, 4 * cam.zoom);
          ctx3d.stroke();
          ctx3d.strokeStyle = sec.color;
          ctx3d.lineWidth = Math.max(1.2, 1.5 * cam.zoom);
          ctx3d.stroke();
        }

        // Start/Finish line
        const p0 = track3D[0], p1 = track3D[1];
        const dx = p1.x - p0.x, dy = p1.y - p0.y, len = Math.hypot(dx, dy) || 1;
        const nx = -dy / len, ny = dx / len;
        const sfA = project3D(p0.x - nx * 4.5, p0.y - ny * 4.5, p0.z + 0.6, w, h);
        const sfB = project3D(p0.x + nx * 4.5, p0.y + ny * 4.5, p0.z + 0.6, w, h);
        ctx3d.beginPath(); ctx3d.moveTo(sfA.sx, sfA.sy); ctx3d.lineTo(sfB.sx, sfB.sy);
        ctx3d.strokeStyle = '#ffffff'; ctx3d.lineWidth = Math.max(1.5, 2 * cam.zoom); ctx3d.stroke();
      }

      // Corner numbers
      ctx3d.font = '600 10px ui-monospace, monospace';
      ctx3d.textAlign = 'center';
      ctx3d.textBaseline = 'middle';
      for (const c of corners3D) {
        const p = project3D(c.x, c.y, c.z + 2.4, w, h);
        ctx3d.fillStyle = 'rgba(185, 185, 195, 0.72)';
        ctx3d.fillText(String(c.n), p.sx, p.sy);
      }

      // Update trails for Driver A & Rival B
      if (Math.abs(t - lastTrailTime) > 0.18) {
        lastTrailTime = t;
        for (const id of [a, b]) {
          const item = carPositions.find(c => c.id === id);
          if (!item) continue;
          const list = trails.get(id) || [];
          list.push({ x: item.x, y: item.y, z: item.z });
          if (list.length > 14) list.shift();
          trails.set(id, list);
        }
      }
      for (const [id, col] of [[b, '#38bdf8'], [a, '#ff4942']]) {
        const list = trails.get(id) || [];
        for (let i = 1; i < list.length; i++) {
          const p1 = project3D(list[i - 1].x, list[i - 1].y, list[i - 1].z + 1.2, w, h);
          const p2 = project3D(list[i].x, list[i].y, list[i].z + 1.2, w, h);
          ctx3d.beginPath(); ctx3d.moveTo(p1.sx, p1.sy); ctx3d.lineTo(p2.sx, p2.sy);
          ctx3d.strokeStyle = col;
          ctx3d.globalAlpha = (i / list.length) * 0.75;
          ctx3d.lineWidth = Math.max(2, 3.2 * cam.zoom);
          ctx3d.stroke();
        }
        ctx3d.globalAlpha = 1;
      }

      // Draw cars sorted back-to-front
      const sorted = carPositions.map(c => {
        const baseP = project3D(c.x, c.y, c.z + 0.5, w, h);
        const topH = (c.id === a || c.id === b) ? 6.5 : 4.2;
        const topP = project3D(c.x, c.y, c.z + topH, w, h);
        return { ...c, baseP, topP };
      }).sort((u, v) => v.baseP.depth - u.baseP.depth);

      projectedHits = [];
      for (const c of sorted) {
        const isA = c.id === a, isB = c.id === b, isL = c.id === leaderId;
        const r = Math.max(4, (isA || isB ? 6.2 : 4.2) * Math.sqrt(cam.zoom));
        projectedHits.push({ id: c.id, sx: c.topP.sx, sy: c.topP.sy });

        // Ground shadow ring
        ctx3d.beginPath();
        ctx3d.arc(c.baseP.sx, c.baseP.sy, r * 0.9, 0, Math.PI * 2);
        ctx3d.fillStyle = isA ? 'rgba(255,73,66,0.32)' : isB ? 'rgba(56,189,248,0.28)' : 'rgba(0,0,0,0.4)';
        ctx3d.fill();

        // Stem
        ctx3d.beginPath(); ctx3d.moveTo(c.baseP.sx, c.baseP.sy); ctx3d.lineTo(c.topP.sx, c.topP.sy);
        ctx3d.strokeStyle = isA ? '#ff4942' : isB ? '#38bdf8' : 'rgba(255,255,255,0.45)';
        ctx3d.lineWidth = isA || isB ? 2 : 1.2;
        ctx3d.stroke();

        // Car sphere
        ctx3d.beginPath();
        ctx3d.arc(c.topP.sx, c.topP.sy, r, 0, Math.PI * 2);
        ctx3d.fillStyle = c.color;
        ctx3d.fill();
        ctx3d.lineWidth = isA || isB ? 2.2 : 1;
        ctx3d.strokeStyle = isA ? '#ff4942' : isB ? '#38bdf8' : '#0c0c0e';
        ctx3d.stroke();

        // Floating tag
        if (labelMode === 'all' || isA || isB || isL) {
          const tag = c.acro + (c.speed != null && (isA || isB) ? ' · ' + Math.round(c.speed) : '');
          ctx3d.font = (isA || isB ? '700 11px' : '600 10px') + ' ui-monospace, monospace';
          const tw = ctx3d.measureText(tag).width + 10;
          const bx = c.topP.sx - tw / 2, by = c.topP.sy - r - 20;
          ctx3d.fillStyle = isA ? 'rgba(255,73,66,0.92)' : isB ? 'rgba(56,189,248,0.9)' : 'rgba(18,18,22,0.82)';
          ctx3d.fillRect(bx, by, tw, 16);
          ctx3d.fillStyle = isA || isB ? '#0c0c0e' : '#f7f6f5';
          ctx3d.textAlign = 'center';
          ctx3d.textBaseline = 'middle';
          ctx3d.fillText(tag, c.topP.sx, by + 8.5);
        }
      }

      // Sync HUD text
      hudClock.textContent = clock(t) + ' · L' + currentLap + '/' + total;
      hudPlay.textContent = running ? 'Pause' : 'Play';
      const telemetryA = state[a], telemetryB = state[b];
      const sA = telemetryA?.speed != null ? Math.round(telemetryA.speed) : dash;
      const sB = telemetryB?.speed != null ? Math.round(telemetryB.speed) : dash;
      const dA = drivers.find(d => d.number === a), dB = drivers.find(d => d.number === b);
      const diffV = telemetryA?.speed != null && telemetryB?.speed != null ? Math.round(telemetryA.speed - telemetryB.speed) : null;
      hudDuel.textContent =
        (dA?.acronym || a) + ' ' + sA + ' km/h (G' + (telemetryA?.gear ?? dash) + ')  ×  ' +
        (dB?.acronym || b) + ' ' + sB + ' km/h (G' + (telemetryB?.gear ?? dash) + ')' +
        (diffV != null ? '  ·  Δ ' + (diffV > 0 ? '+' : '') + diffV + ' km/h' : '');
    }

    function render(now,force=false) {
      const t=display(), key=windows(t);
      const tick=force || now-lastTick>=250;
      const state={};
      const leaderId = leaders[upper(leaders, t, r => r.t) - 1]?.driver ?? null;
      let lap=timeline[upper(timeline,t,r=>r.t)-1]?.lap || 1;
      let ax = null, ay = null;
      const carPositions3D = [];
      for (const [id,g] of markers) {
        const car=sample(id,t,key);
        if (car && (tick || modalOpen)) {
          state[id] = car;
          lap = Math.max(lap, car.lap || 1);
        }
        if (car?.trackPos == null) {
          if (g.getAttribute('visibility') !== 'hidden') g.setAttribute('visibility','hidden');
          trails.delete(id);
          continue;
        }
        if (g.hasAttribute('visibility')) g.removeAttribute('visibility');
        const [x,y]=point(car.trackPos);
        g.setAttribute('transform','translate('+x.toFixed(3)+' '+y.toFixed(3)+')');
        if (id === a) { ax = x; ay = y; }
        const isLeader = id === leaderId;
        if (g.classList.contains('lc-leader') !== isLeader) g.classList.toggle('lc-leader', isLeader);
        if (modalOpen) {
          const drv = drivers.find(d => d.number === id);
          const colRaw = String(drv?.teamColour || '').replace(/^#/, '');
          const z = elevation(car.trackPos);
          carPositions3D.push({
            id, x: x - trackCenter.cx, y: y - trackCenter.cy, z,
            acro: drv?.acronym || String(id),
            color: /^[a-f\d]{6}$/i.test(colRaw) ? '#' + colRaw : '#b3b1b5',
            speed: car.speed, gear: car.gear
          });
        }
      }

      // Smooth 2D Follow Cam viewBox lerp + keep wind compass anchored in corner
      const targetVb = followCam && ax != null
        ? { x: ax - 41, y: ay - 41, w: 82, h: 82 }
        : overview;
      const k = force ? 1 : 0.16;
      if (Math.abs(vb.x - targetVb.x) > 0.04 || Math.abs(vb.y - targetVb.y) > 0.04 || Math.abs(vb.w - targetVb.w) > 0.04) {
        vb.x += (targetVb.x - vb.x) * k;
        vb.y += (targetVb.y - vb.y) * k;
        vb.w += (targetVb.w - vb.w) * k;
        vb.h += (targetVb.h - vb.h) * k;
        map.setAttribute('viewBox', vb.x.toFixed(2) + ' ' + vb.y.toFixed(2) + ' ' + vb.w.toFixed(2) + ' ' + vb.h.toFixed(2));
        const sc = vb.w / 224;
        wind.setAttribute('transform', 'translate(' + (vb.x + vb.w - 17 * sc).toFixed(2) + ' ' + (vb.y + 16 * sc).toFixed(2) + ') scale(' + sc.toFixed(3) + ')');
      }

      if (modalOpen) draw3DScene(carPositions3D, state, t, leaderId, lap);
      if (!tick) return;
      lastTick=now;
      timer.textContent=clock(t); lapRead.textContent='Lap '+lap+'/'+total;
      sync.textContent='Feed: '+clock(raw)+' · Screen (TV -'+delay+'s): '+clock(t);
      scrub.value=raw; goto.value=lap;
      delaySlider.setAttribute('aria-valuetext',delay+' seconds');
      scrub.setAttribute('aria-valuetext',clock(raw));
      status.textContent=cache.get(key)?.cars ? '' : cache.get(key)?.retry ? 'Telemetry unavailable · retrying' : 'Loading telemetry';
      const w=weather[upper(weather,t,r=>r.t)-1];
      const dir=number(w?.windDirection);
      wind.setAttribute('visibility',dir==null?'hidden':'visible');
      if (dir!=null) { arrow.setAttribute('transform','rotate('+dir+')'); windText.textContent='Wind direction: '+dir+'°'; }
      updateCockpit(state,t);
      host.onTick?.({displayTimeS:t,rawTimeS:raw,tvDelayS:delay,currentLap:lap,driverA:a,driverB:b,carsState:state});
    }

    function pickDriver(id, rival) {
      if (id === (rival ? b : a)) return;
      if (rival) setDrivers(a, id); else setDrivers(id, b);
      host.onDriverPicked?.(id, rival);
    }

    function setDrivers(first,second) {
      if (dead) return;
      const newA=ids.includes(+first) ? +first : a;
      let newB=ids.includes(+second) ? +second : b;
      if (newA===newB && newA===a && b!==a) { a=b; b=newB; }
      else {
        if (newA===newB) newB=ids.find(id=>id===a && id!==newA) ?? ids.find(id=>id!==newA);
        a=newA; b=newB;
      }
      pickA.value=a; pickB.value=b;
      for (const id of [b, a]) if (markers.has(id)) map.append(markers.get(id));
      for (const [id,g] of markers) {
        const isA = id === a, isB = id === b;
        g.classList.toggle('lc-a', isA);
        g.classList.toggle('lc-b', isB);
      }
      render(performance.now(),true);
    }

    function pause() {
      running=false; cancelAnimationFrame(frame);
      play.textContent='Play';
      play.setAttribute('aria-pressed','false');
      hudPlay.textContent='Play';
    }
    function animate(now) {
      if (!running || dead) return;
      raw=Math.min(duration,raw+(now-last)*rate/1000);
      last=now;
      if (raw>=duration) pause();
      render(now,!running);
      if (running && !dead) frame=requestAnimationFrame(animate);
    }
    function startPlay() {
      if (running || dead) return;
      if (raw>=duration) raw=0;
      running=true; last=performance.now();
      play.textContent='Pause'; play.setAttribute('aria-pressed','true');
      hudPlay.textContent='Pause';
      frame=requestAnimationFrame(animate);
    }
    function togglePlay() {
      if (running) pause(); else startPlay();
      host.onPlaybackToggled?.(running ? 'play' : 'pause', rate);
    }
    play.addEventListener('click',togglePlay);
    function seek(value) {
      raw=clamp(value,duration); last=performance.now(); render(last,true);
    }
    function setRate(v) { rate=+v || 1; speed.value=String(rate); hudSpeed.value=String(rate); }
    function setDelay(v) { delay=clamp(+v || 0, 60); delaySlider.value=String(delay); render(performance.now(),true); }
    function jumpToLap(l) { if(starts.has(+l)) seek(starts.get(+l)+delay); }
    speed.addEventListener('change',()=>{rate=+speed.value;});
    goto.addEventListener('change',()=>{jumpToLap(+goto.value);});
    scrub.addEventListener('input',()=>seek(+scrub.value));
    delaySlider.addEventListener('input',()=>{delay=+delaySlider.value; render(performance.now(),true);});
    pickA.addEventListener('change',()=>pickDriver(+pickA.value,false));
    pickB.addEventListener('change',()=>pickDriver(+pickB.value,true));
    setDrivers(a,b);
    return {play:startPlay,pause,togglePlay,seek,setRate,setDelay,jumpToLap,setDrivers,open3D:openModal3D,close3D:closeModal3D,isRunning:()=>running,getState:()=>({raw,display:display(),delay,rate,running,driverA:a,driverB:b}),destroy() {
      dead=true; pause();
      document.removeEventListener('keydown', onEsc);
      resize3D?.disconnect();
      modal.remove();
      for (const entry of cache.values()) clearTimeout(entry.timer);
      cache.clear(); positionCache.clear(); root.remove();
      mapPanel.remove(); cockpit.remove();
    }};
  }
  window.F1Modules = window.F1Modules || {};
  window.F1Modules.liveCabine = { mount };
})();
