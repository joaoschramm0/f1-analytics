(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const COLOR_RED = '#ff5045';
  const COLOR_SKY = '#38bdf8';
  const COLOR_GAIN = '#5ee6a0';
  const COLOR_LINE = '#343437';
  const COLOR_DIM = '#bab9be';
  const COLOR_INK = '#f4f4f6';

  /* ── Safe DOM / SVG Helpers ─────────────────────────────────────────────── */

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function svgEl(parent, tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v != null) node.setAttribute(k, String(v));
      }
    }
    if (text != null) node.textContent = String(text);
    if (parent) parent.appendChild(node);
    return node;
  }

  /* ── Formatting Helpers ─────────────────────────────────────────────────── */

  function isNum(v) {
    return typeof v === 'number' && Number.isFinite(v);
  }

  function toNum(v) {
    if (v == null || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function fmtNum(n, decimals) {
    const val = toNum(n);
    if (val == null) return '—';
    const d = decimals == null ? 0 : decimals;
    return val.toLocaleString('pt-BR', {
      minimumFractionDigits: d,
      maximumFractionDigits: d,
    });
  }

  function parseTs(iso) {
    if (!iso) return null;
    const ms = Date.parse(iso);
    return Number.isFinite(ms) ? ms : null;
  }

  function fmtTime(iso, withSeconds) {
    const ms = parseTs(iso);
    if (ms == null) return '—';
    const d = new Date(ms);
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    if (!withSeconds) return `${hh}:${mm}`;
    const ss = String(d.getSeconds()).padStart(2, '0');
    return `${hh}:${mm}:${ss}`;
  }

  function fmtDuration(seconds) {
    const s = toNum(seconds);
    if (s == null || s < 0) return '—';
    const totalMs = Math.round(s * 1000);
    const hours = Math.floor(totalMs / 3600000);
    const mins = Math.floor((totalMs % 3600000) / 60000);
    const secs = Math.floor((totalMs % 60000) / 1000);
    const ms = totalMs % 1000;
    const secStr = `${String(secs).padStart(2, '0')},${String(ms).padStart(3, '0')}`;
    if (hours > 0) {
      return `${hours}:${String(mins).padStart(2, '0')}:${secStr}`;
    }
    if (mins > 0) {
      return `${mins}:${secStr}`;
    }
    return `${secs},${String(ms).padStart(3, '0')} s`;
  }

  function fmtGap(gapRaw, gapS, isLeader) {
    if (gapRaw != null && String(gapRaw).trim() !== '') {
      const raw = String(gapRaw).trim();
      const numeric = Number(raw);
      if (Number.isFinite(numeric)) {
        if (numeric === 0) return isLeader ? 'Líder' : '0,000 s';
        return `+${fmtNum(Math.abs(numeric), 3)} s`;
      }
      return raw;
    }
    const g = toNum(gapS);
    if (g != null) {
      if (g === 0) return isLeader ? 'Líder' : '0,000 s';
      return `+${fmtNum(Math.abs(g), 3)} s`;
    }
    return isLeader ? 'Líder' : '—';
  }

  function normalizeColor(raw) {
    if (!raw || typeof raw !== 'string') return '#8a8a93';
    const trimmed = raw.trim();
    if (/^#[0-9a-fA-F]{3,8}$/.test(trimmed)) return trimmed;
    if (/^[0-9a-fA-F]{3,8}$/.test(trimmed)) return `#${trimmed}`;
    return '#8a8a93';
  }

  function cardinalDirection(deg) {
    const d = toNum(deg);
    if (d == null) return '';
    const dirs = ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'];
    const idx = Math.round((((d % 360) + 360) % 360) / 45) % 8;
    return dirs[idx];
  }

  function sortByTime(arr) {
    if (!Array.isArray(arr) || arr.length === 0) return [];
    return arr
      .map((item, idx) => ({ item, ts: parseTs(item && item.recordedAt), idx }))
      .sort((a, b) => {
        if (a.ts == null && b.ts == null) return a.idx - b.idx;
        if (a.ts == null) return 1;
        if (b.ts == null) return -1;
        return a.ts - b.ts || a.idx - b.idx;
      })
      .map((entry) => entry.item);
  }

  function buildDriverIndex(session) {
    const byNumber = new Map();
    const teamColor = new Map();
    const drivers = (session && Array.isArray(session.drivers)) ? session.drivers : [];
    for (const d of drivers) {
      if (!d) continue;
      const num = toNum(d.number);
      const color = normalizeColor(d.teamColour);
      if (num != null) {
        byNumber.set(num, {
          number: num,
          name: d.name || `#${num}`,
          acronym: d.acronym || String(num),
          team: d.team || '',
          teamColour: color,
        });
      }
      if (d.team && !teamColor.has(d.team)) {
        teamColor.set(d.team, color);
      }
    }
    return { byNumber, teamColor };
  }

  function getDriverInfo(driverIndex, driverNum) {
    const num = toNum(driverNum);
    if (num != null && driverIndex.byNumber.has(num)) {
      return driverIndex.byNumber.get(num);
    }
    return {
      number: num,
      name: num != null ? `Piloto #${num}` : '—',
      acronym: num != null ? `#${num}` : '—',
      team: '',
      teamColour: '#8a8a93',
    };
  }

  function createDriverChip(info, compact) {
    const chip = el('span', 'rc-driver-chip');
    const bar = el('span', 'rc-team-bar');
    bar.style.backgroundColor = info.teamColour;
    chip.appendChild(bar);
    if (!compact && info.number != null) {
      chip.appendChild(el('span', 'rc-driver-num', String(info.number)));
    }
    chip.appendChild(el('span', 'rc-driver-acr', info.acronym));
    if (!compact && info.name && info.name !== info.acronym) {
      chip.appendChild(el('span', 'rc-driver-name', info.name));
    }
    return chip;
  }

  function createEmptyBox(message) {
    return el('div', 'rc-empty', message);
  }

  function createKpi(label, value, toneClass) {
    const kpi = el('span', 'rc-kpi');
    kpi.appendChild(el('span', 'rc-kpi-label', label));
    kpi.appendChild(el('span', `rc-kpi-val${toneClass ? ' ' + toneClass : ''}`, value));
    return kpi;
  }

  /* ── 1. renderWeatherBar(containerEl, weather) ──────────────────────────── */

  function renderWeatherBar(containerEl, weather) {
    if (!containerEl) return;
    containerEl.replaceChildren();

    const samples = sortByTime(weather);
    if (samples.length === 0) {
      const bar = el('div', 'rc-weather-bar rc-weather-bar--empty', 'Sem dados meteorológicos');
      containerEl.appendChild(bar);
      return;
    }

    const latest = samples[samples.length - 1];
    const trackVals = samples.map((s) => toNum(s.trackTemp)).filter(isNum);
    const airVals = samples.map((s) => toNum(s.airTemp)).filter(isNum);
    const anyRain = samples.some((s) => (toNum(s.rainfall) || 0) > 0);
    const latestRain = (toNum(latest.rainfall) || 0) > 0;

    const bar = el('div', 'rc-weather-bar');
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Telemetria meteorológica da pista');

    function addItem(label, valueNode, titleText) {
      const item = el('div', 'rc-weather-item');
      if (titleText) item.title = titleText;
      item.appendChild(el('span', 'rc-weather-label', label));
      item.appendChild(valueNode);
      bar.appendChild(item);
    }

    // Track temp
    const trackSpan = el('span', 'rc-weather-value rc-weather-value--track', `${fmtNum(latest.trackTemp, 1)} °C`);
    let trackTitle = 'Temperatura da pista';
    if (trackVals.length > 1) {
      const minT = Math.min(...trackVals);
      const maxT = Math.max(...trackVals);
      trackTitle = `Pista: mín ${fmtNum(minT, 1)} °C · máx ${fmtNum(maxT, 1)} °C`;
      if (maxT - minT >= 0.5) {
        trackSpan.appendChild(document.createTextNode(' '));
        trackSpan.appendChild(el('span', 'rc-weather-range', `(${fmtNum(minT, 0)}–${fmtNum(maxT, 0)})`));
      }
    }
    addItem('Pista', trackSpan, trackTitle);

    // Air temp
    const airSpan = el('span', 'rc-weather-value rc-weather-value--air', `${fmtNum(latest.airTemp, 1)} °C`);
    let airTitle = 'Temperatura do ar';
    if (airVals.length > 1) {
      const minA = Math.min(...airVals);
      const maxA = Math.max(...airVals);
      airTitle = `Ar: mín ${fmtNum(minA, 1)} °C · máx ${fmtNum(maxA, 1)} °C`;
    }
    addItem('Ar', airSpan, airTitle);

    // Rain status
    const rainPill = el(
      'span',
      `rc-rain-pill ${latestRain ? 'rc-rain-pill--wet' : 'rc-rain-pill--dry'}`,
      latestRain ? 'Chuva' : anyRain ? 'Seco · Chuva prévia' : 'Seco'
    );
    addItem('Chuva', rainPill, anyRain ? 'Chuva registrada durante a sessão' : 'Pista seca durante a sessão');

    // Humidity
    addItem('Umidade', el('span', 'rc-weather-value', `${fmtNum(latest.humidity, 0)}%`), 'Umidade relativa do ar');

    // Pressure
    addItem('Pressão', el('span', 'rc-weather-value', `${fmtNum(latest.pressure, 1)} mbar`), 'Pressão atmosférica');

    // Wind + rotated SVG arrow
    const windWrap = el('span', 'rc-weather-value');
    windWrap.style.display = 'inline-flex';
    windWrap.style.alignItems = 'center';
    windWrap.style.gap = '4px';

    const windDeg = toNum(latest.windDirection);
    const arrow = svgEl(null, 'svg', {
      class: 'rc-wind-arrow',
      viewBox: '0 0 16 16',
      'aria-hidden': 'true',
    });
    const g = svgEl(arrow, 'g', {
      transform: `rotate(${windDeg != null ? windDeg : 0} 8 8)`,
    });
    svgEl(g, 'line', {
      x1: 8, y1: 13, x2: 8, y2: 3.5,
      stroke: 'currentColor', 'stroke-width': 1.6, 'stroke-linecap': 'round',
    });
    svgEl(g, 'polygon', {
      points: '8,2 5.2,6.2 10.8,6.2',
      fill: 'currentColor',
    });
    windWrap.appendChild(arrow);
    windWrap.appendChild(document.createTextNode(`${fmtNum(latest.windSpeed, 1)} m/s`));

    const card = cardinalDirection(windDeg);
    const windTitle = windDeg != null
      ? `Vento: ${fmtNum(latest.windSpeed, 1)} m/s · Direção ${Math.round(windDeg)}° (${card})`
      : 'Velocidade do vento';
    addItem('Vento', windWrap, windTitle);

    containerEl.appendChild(bar);
  }

  /* ── 2. renderWindOverlay(svgEl, weather) ───────────────────────────────── */

  function renderWindOverlay(targetSvg, weather) {
    if (!targetSvg) return;

    const existing = targetSvg.querySelectorAll('[data-rc-wind="true"]');
    for (const node of existing) node.remove();

    const samples = sortByTime(weather);
    if (samples.length === 0) return;

    const latest = samples[samples.length - 1];
    const speed = toNum(latest.windSpeed);
    const deg = toNum(latest.windDirection);
    if (speed == null && deg == null) return;

    const root = svgEl(targetSvg, 'g', {
      class: 'rc-wind-overlay',
      'data-rc-wind': 'true',
      transform: 'translate(162, 18)',
      'aria-label': `Vento ${fmtNum(speed, 1)} m/s ${cardinalDirection(deg)}`,
    });

    // Subtle compass dial
    svgEl(root, 'circle', {
      cx: 0, cy: 0, r: 13.5,
      fill: 'rgba(16, 16, 18, 0.84)',
      stroke: COLOR_LINE,
      'stroke-width': 0.85,
    });

    // Cardinal tick marks
    svgEl(root, 'line', { x1: 0, y1: -13.5, x2: 0, y2: -11.5, stroke: '#76767f', 'stroke-width': 0.7 });
    svgEl(root, 'line', { x1: 13.5, y1: 0, x2: 11.5, y2: 0, stroke: '#55555d', 'stroke-width': 0.6 });
    svgEl(root, 'line', { x1: 0, y1: 13.5, x2: 0, y2: 11.5, stroke: '#55555d', 'stroke-width': 0.6 });
    svgEl(root, 'line', { x1: -13.5, y1: 0, x2: -11.5, y2: 0, stroke: '#55555d', 'stroke-width': 0.6 });

    // North indicator
    svgEl(root, 'text', {
      x: 0, y: -7.5,
      'text-anchor': 'middle',
      'font-size': 4.1,
      'font-family': 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fill: COLOR_DIM,
    }, 'N');

    // Wind vector arrow
    const arrowColor = (speed != null && speed >= 8) ? COLOR_RED : COLOR_SKY;
    const vec = svgEl(root, 'g', {
      transform: `rotate(${deg != null ? deg : 0})`,
    });
    svgEl(vec, 'line', {
      x1: 0, y1: 7, x2: 0, y2: -4.2,
      stroke: arrowColor,
      'stroke-width': 1.5,
      'stroke-linecap': 'round',
    });
    svgEl(vec, 'polygon', {
      points: '0,-7 -2.6,-2.8 2.6,-2.8',
      fill: arrowColor,
    });

    // Speed readout under compass
    svgEl(root, 'text', {
      x: 0, y: 19.5,
      'text-anchor': 'middle',
      'font-size': 5.2,
      'font-family': 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fill: COLOR_INK,
      stroke: '#101012',
      'stroke-width': 1.8,
      'paint-order': 'stroke',
    }, `${fmtNum(speed, 1)} m/s`);
  }

  /* ── 3. renderRaceTab(containerEl, state) ───────────────────────────────── */

  function renderWeatherChartPanel(weather) {
    const panel = el('section', 'rc-panel rc-weather-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Clima ao longo da sessão'));

    const samples = sortByTime(weather).filter((s) => parseTs(s.recordedAt) != null);
    const hasRain = samples.some((s) => (toNum(s.rainfall) || 0) > 0);

    const legend = el('div', 'rc-legend');
    function addLegend(label, color, isBand) {
      const item = el('span', 'rc-legend-item');
      const sw = el('span', isBand ? 'rc-legend-swatch rc-legend-swatch--band' : 'rc-legend-swatch');
      sw.style.color = color;
      item.appendChild(sw);
      item.appendChild(document.createTextNode(label));
      legend.appendChild(item);
    }
    addLegend('Pista °C', COLOR_RED, false);
    addLegend('Ar °C', COLOR_SKY, false);
    if (hasRain) addLegend('Chuva', COLOR_SKY, true);
    head.appendChild(legend);
    panel.appendChild(head);

    if (samples.length < 2) {
      panel.appendChild(createEmptyBox('Dados meteorológicos insuficientes para traçar o gráfico da sessão.'));
      return panel;
    }

    const times = samples.map((s) => parseTs(s.recordedAt));
    const tMin = times[0];
    const tMax = Math.max(times[times.length - 1], tMin + 1);

    const trackVals = samples.map((s) => toNum(s.trackTemp)).filter(isNum);
    const airVals = samples.map((s) => toNum(s.airTemp)).filter(isNum);
    const allTemps = [...trackVals, ...airVals];

    if (allTemps.length === 0) {
      panel.appendChild(createEmptyBox('Temperaturas indisponíveis para esta sessão.'));
      return panel;
    }

    const rawMin = Math.min(...allTemps);
    const rawMax = Math.max(...allTemps);
    const yMin = Math.floor((rawMin - 2) / 2) * 2;
    const yMax = Math.ceil((rawMax + 2) / 2) * 2;
    const ySpan = Math.max(4, yMax - yMin);

    const W = 560;
    const H = 190;
    const padL = 40;
    const padR = 14;
    const padT = 12;
    const padB = 24;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xOf = (ts) => padL + ((ts - tMin) / (tMax - tMin)) * plotW;
    const yOf = (val) => padT + plotH - ((val - yMin) / ySpan) * plotH;

    const wrap = el('div', 'rc-chart-wrap');
    const chart = svgEl(wrap, 'svg', {
      class: 'rc-chart',
      viewBox: `0 0 ${W} ${H}`,
      role: 'img',
      'aria-label': 'Evolução das temperaturas da pista e do ar ao longo da sessão',
    });

    // Rainfall highlight bands
    for (let i = 0; i < samples.length; i++) {
      if ((toNum(samples[i].rainfall) || 0) > 0) {
        const x1 = xOf(times[i]);
        const nextTs = i + 1 < times.length ? times[i + 1] : tMax;
        const x2 = Math.max(x1 + 2, xOf(nextTs));
        svgEl(chart, 'rect', {
          x: x1.toFixed(1),
          y: padT,
          width: (x2 - x1).toFixed(1),
          height: plotH,
          fill: 'rgba(56, 189, 248, 0.16)',
        });
      }
    }

    // Horizontal grid & Y ticks
    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const val = yMin + (ySpan * i) / yTicks;
      const y = yOf(val);
      svgEl(chart, 'line', {
        x1: padL, x2: W - padR, y1: y.toFixed(1), y2: y.toFixed(1),
        stroke: '#2b2b30', 'stroke-width': 1,
      });
      svgEl(chart, 'text', {
        x: padL - 6, y: (y + 3.5).toFixed(1),
        'text-anchor': 'end', 'font-size': 10,
      }, `${fmtNum(val, 0)}°`);
    }

    // X-axis time labels
    const xTicks = 4;
    for (let i = 0; i <= xTicks; i++) {
      const ts = tMin + ((tMax - tMin) * i) / xTicks;
      const x = xOf(ts);
      svgEl(chart, 'text', {
        x: x.toFixed(1),
        y: H - 5,
        'text-anchor': i === 0 ? 'start' : i === xTicks ? 'end' : 'middle',
        'font-size': 10,
      }, fmtTime(new Date(ts).toISOString(), false));
    }

    function drawSeries(key, color, width) {
      let d = '';
      let open = false;
      for (let i = 0; i < samples.length; i++) {
        const v = toNum(samples[i][key]);
        if (v == null) {
          open = false;
          continue;
        }
        const cmd = open ? 'L' : 'M';
        d += `${cmd}${xOf(times[i]).toFixed(1)} ${yOf(v).toFixed(1)} `;
        open = true;
      }
      if (d) {
        svgEl(chart, 'path', {
          d: d.trim(),
          fill: 'none',
          stroke: color,
          'stroke-width': width,
          'stroke-linejoin': 'round',
          'stroke-linecap': 'round',
        });
      }
    }

    drawSeries('airTemp', COLOR_SKY, 1.8);
    drawSeries('trackTemp', COLOR_RED, 2.1);

    panel.appendChild(wrap);

    // Footer telemetry stats
    const humVals = samples.map((s) => toNum(s.humidity)).filter(isNum);
    const windVals = samples.map((s) => toNum(s.windSpeed)).filter(isNum);
    const foot = el('div', 'rc-chart-foot');

    if (trackVals.length) {
      foot.appendChild(el('span', null, `Pista: ${fmtNum(Math.min(...trackVals), 1)}–${fmtNum(Math.max(...trackVals), 1)} °C`));
    }
    if (airVals.length) {
      foot.appendChild(el('span', null, `Ar: ${fmtNum(Math.min(...airVals), 1)}–${fmtNum(Math.max(...airVals), 1)} °C`));
    }
    if (humVals.length) {
      const avgHum = humVals.reduce((a, b) => a + b, 0) / humVals.length;
      foot.appendChild(el('span', null, `Umidade méd.: ${fmtNum(avgHum, 0)}%`));
    }
    if (windVals.length) {
      foot.appendChild(el('span', null, `Vento máx.: ${fmtNum(Math.max(...windVals), 1)} m/s`));
    }
    panel.appendChild(foot);

    return panel;
  }

  function classifyFlagBadge(ev) {
    const flag = (ev.flag || '').trim().toUpperCase();
    const cat = (ev.category || '').trim().toUpperCase();
    const msg = (ev.message || '').trim().toUpperCase();

    if (flag === 'DOUBLE YELLOW') return { label: 'DOUBLE YELLOW', cls: 'rc-flag--double-yellow' };
    if (flag === 'YELLOW') return { label: 'YELLOW', cls: 'rc-flag--yellow' };
    if (flag === 'GREEN') return { label: 'GREEN', cls: 'rc-flag--green' };
    if (flag === 'RED') return { label: 'RED', cls: 'rc-flag--red' };
    if (flag === 'BLACK AND WHITE') return { label: 'BLACK & WHITE', cls: 'rc-flag--bw' };
    if (flag === 'CHEQUERED') return { label: 'CHEQUERED', cls: 'rc-flag--chequered' };
    if (flag === 'BLUE') return { label: 'BLUE', cls: 'rc-flag--blue' };
    if (flag === 'CLEAR') return { label: 'CLEAR', cls: 'rc-flag--green' };

    if (cat === 'SAFETYCAR' || msg.includes('VIRTUAL SAFETY CAR') || msg.includes('VSC')) {
      const isVsc = msg.includes('VIRTUAL') || msg.includes('VSC');
      return { label: isVsc ? 'VSC' : 'SC', cls: 'rc-flag--sc' };
    }
    if (msg.includes('SAFETY CAR')) {
      return { label: 'SC', cls: 'rc-flag--sc' };
    }
    if (flag) {
      return { label: flag, cls: 'rc-flag--neutral' };
    }
    if (cat) {
      return { label: cat, cls: 'rc-flag--neutral' };
    }
    return null;
  }

  function isSafetyCarEvent(ev) {
    const cat = (ev.category || '').toUpperCase();
    const msg = (ev.message || '').toUpperCase();
    return cat === 'SAFETYCAR' || msg.includes('SAFETY CAR') || msg.includes('VSC');
  }

  function isFlagEvent(ev) {
    const flag = (ev.flag || '').trim();
    const cat = (ev.category || '').toUpperCase();
    return flag.length > 0 || cat === 'FLAG';
  }

  function matchesDriverEvent(ev, selectedDriver, driverInfo) {
    const selNum = toNum(selectedDriver);
    if (selNum == null) return false;
    if (toNum(ev.driver) === selNum) return true;
    const msg = (ev.message || '').toUpperCase();
    if (!msg) return false;
    if (msg.includes(`CAR ${selNum} `) || msg.endsWith(`CAR ${selNum}`) || msg.includes(`CAR ${selNum}(`)) {
      return true;
    }
    if (driverInfo && driverInfo.acronym && driverInfo.acronym.length === 3) {
      const acr = driverInfo.acronym.toUpperCase();
      if (msg.includes(`(${acr})`) || msg.includes(` ${acr} `)) return true;
    }
    return false;
  }

  function renderRaceControlPanel(raceControl, selectedDriver, driverIndex) {
    const panel = el('section', 'rc-panel rc-rc-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Direção de Prova'));

    const events = sortByTime(raceControl).reverse(); // newest first
    const countBadge = el('span', 'rc-panel-meta', `${events.length} eventos`);
    head.appendChild(countBadge);
    panel.appendChild(head);

    if (events.length === 0) {
      panel.appendChild(createEmptyBox('Nenhuma mensagem da Direção de Prova registrada nesta sessão.'));
      return panel;
    }

    const selInfo = getDriverInfo(driverIndex, selectedDriver);
    let activeFilter = 'all';

    const pillsWrap = el('div', 'rc-pills');
    pillsWrap.setAttribute('role', 'group');
    pillsWrap.setAttribute('aria-label', 'Filtrar mensagens da Direção de Prova');

    const filters = [
      { id: 'all', label: 'Todos' },
      { id: 'flags', label: 'Bandeiras' },
      { id: 'sc', label: 'SC / VSC' },
      { id: 'driver', label: selInfo.acronym && toNum(selectedDriver) != null ? `Piloto (${selInfo.acronym})` : 'Piloto' },
    ];

    const listEl = el('div', 'rc-rc-list');
    const pillButtons = [];

    function renderList() {
      listEl.replaceChildren();
      const filtered = events.filter((ev) => {
        if (activeFilter === 'flags') return isFlagEvent(ev);
        if (activeFilter === 'sc') return isSafetyCarEvent(ev);
        if (activeFilter === 'driver') return matchesDriverEvent(ev, selectedDriver, selInfo);
        return true;
      });

      countBadge.textContent = `${filtered.length} / ${events.length} eventos`;

      if (filtered.length === 0) {
        listEl.appendChild(createEmptyBox('Nenhum evento encontrado para este filtro.'));
        return;
      }

      for (const ev of filtered) {
        const isDriverHit = matchesDriverEvent(ev, selectedDriver, selInfo);
        const row = el('div', `rc-rc-item${isDriverHit ? ' rc-rc-item--driver' : ''}`);
        row.appendChild(el('span', 'rc-rc-time', fmtTime(ev.recordedAt, true)));

        const badges = el('div', 'rc-rc-badges');
        if (toNum(ev.lap) != null) {
          badges.appendChild(el('span', 'rc-lap-tag', `V${toNum(ev.lap)}`));
        }
        const badge = classifyFlagBadge(ev);
        if (badge) {
          badges.appendChild(el('span', `rc-flag-badge ${badge.cls}`, badge.label));
        }
        row.appendChild(badges);

        row.appendChild(el('span', 'rc-rc-msg', ev.message || '—'));
        listEl.appendChild(row);
      }
    }

    for (const f of filters) {
      const btn = el('button', 'rc-pill', f.label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', f.id === activeFilter ? 'true' : 'false');
      btn.addEventListener('click', () => {
        activeFilter = f.id;
        for (const [id, b] of pillButtons) {
          b.setAttribute('aria-pressed', id === activeFilter ? 'true' : 'false');
        }
        renderList();
      });
      pillButtons.push([f.id, btn]);
      pillsWrap.appendChild(btn);
    }

    panel.appendChild(pillsWrap);
    panel.appendChild(listEl);
    renderList();

    return panel;
  }

  function renderPositionsPanel(positions, startingGrid, results, selectedDriver, driverIndex, session) {
    const panel = el('section', 'rc-panel rc-positions-panel rc-span-2');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Evolução de Posições'));

    const selNum = toNum(selectedDriver);
    const gridArr = Array.isArray(startingGrid) ? startingGrid : [];
    const resArr = Array.isArray(results) ? results : [];

    // Grid -> Finish KPI badge for selectedDriver
    const gridRow = gridArr.find((r) => toNum(r.driver) === selNum);
    const resRow = resArr.find((r) => toNum(r.driver) === selNum);
    const kpiRow = el('div', 'rc-kpi-row');

    if (gridRow && resRow && toNum(gridRow.position) != null) {
      const gPos = toNum(gridRow.position);
      if (resRow.dsq) {
        kpiRow.appendChild(createKpi('Grid → Chegada', `P${gPos} → DSQ`, 'rc-loss'));
      } else if (resRow.dns) {
        kpiRow.appendChild(createKpi('Grid → Chegada', `P${gPos} → DNS`, 'rc-loss'));
      } else if (resRow.dnf) {
        kpiRow.appendChild(createKpi('Grid → Chegada', `P${gPos} → DNF`, 'rc-loss'));
      } else if (toNum(resRow.position) != null) {
        const fPos = toNum(resRow.position);
        const delta = gPos - fPos; // positive = gained positions
        const deltaStr = delta > 0 ? `+${delta} pos` : delta < 0 ? `${delta} pos` : '0 pos';
        const tone = delta > 0 ? 'rc-gain' : delta < 0 ? 'rc-loss' : 'rc-dim';
        kpiRow.appendChild(createKpi('Grid → Chegada', `P${gPos} → P${fPos} (${deltaStr})`, tone));
      }
    }
    head.appendChild(kpiRow);
    panel.appendChild(head);

    const posArr = Array.isArray(positions) ? positions : [];
    const sessionType = ((session && (session.sessionType || session.sessionName)) || '').toLowerCase();
    const isRaceLike = sessionType.includes('race') || sessionType.includes('sprint') || sessionType.includes('corrida');

    if (posArr.length === 0) {
      const msg = isRaceLike
        ? 'Sem registros de evolução de posições disponíveis para esta sessão.'
        : 'Evolução de posições em pista disponível apenas em sessões de Corrida / Sprint.';
      panel.appendChild(createEmptyBox(msg));
      return panel;
    }

    // Group position series by driver
    const seriesByDriver = new Map();
    let tMin = Infinity;
    let tMax = -Infinity;
    let maxPos = 20;

    for (const p of posArr) {
      const dNum = toNum(p.driver);
      const ts = parseTs(p.recordedAt);
      const pos = toNum(p.position);
      if (dNum == null || ts == null || pos == null || pos <= 0) continue;
      if (ts < tMin) tMin = ts;
      if (ts > tMax) tMax = ts;
      if (pos > maxPos) maxPos = pos;
      let list = seriesByDriver.get(dNum);
      if (!list) {
        list = [];
        seriesByDriver.set(dNum, list);
      }
      list.push({ ts, pos });
    }

    if (seriesByDriver.size === 0 || !Number.isFinite(tMin)) {
      panel.appendChild(createEmptyBox('Sem amostras válidas de posição para traçar o gráfico.'));
      return panel;
    }

    if (tMax <= tMin) tMax = tMin + 1;
    maxPos = Math.min(24, Math.max(maxPos, 20));

    // Sort and compress consecutive identical positions (keeping endpoints for crisp step lines)
    for (const [dNum, list] of seriesByDriver.entries()) {
      list.sort((a, b) => a.ts - b.ts);
      const compact = [];
      for (let i = 0; i < list.length; i++) {
        const cur = list[i];
        const prev = compact[compact.length - 1];
        const next = list[i + 1];
        if (!prev || cur.pos !== prev.pos || !next || next.pos !== cur.pos) {
          compact.push(cur);
        }
      }
      seriesByDriver.set(dNum, compact);
    }

    // Identify teammate and top-3 finishers
    const selInfo = getDriverInfo(driverIndex, selNum);
    let teammateNum = null;
    if (selInfo.team) {
      for (const [num, info] of driverIndex.byNumber.entries()) {
        if (num !== selNum && info.team === selInfo.team) {
          teammateNum = num;
          break;
        }
      }
    }

    const top3Nums = [];
    if (resArr.length > 0) {
      const sortedRes = [...resArr]
        .filter((r) => toNum(r.position) != null)
        .sort((a, b) => toNum(a.position) - toNum(b.position));
      for (const r of sortedRes.slice(0, 3)) {
        const n = toNum(r.driver);
        if (n != null && n !== selNum) top3Nums.push(n);
      }
    } else {
      const byLastPos = [...seriesByDriver.entries()]
        .map(([num, list]) => ({ num, pos: list[list.length - 1].pos }))
        .sort((a, b) => a.pos - b.pos);
      for (const item of byLastPos.slice(0, 3)) {
        if (item.num !== selNum) top3Nums.push(item.num);
      }
    }

    const highlightSet = new Set(top3Nums);
    if (teammateNum != null && seriesByDriver.has(teammateNum)) {
      highlightSet.add(teammateNum);
    }

    const W = 880;
    const H = 240;
    const padL = 34;
    const padR = 64;
    const padT = 14;
    const padB = 24;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xOf = (ts) => padL + ((ts - tMin) / (tMax - tMin)) * plotW;
    const yOf = (pos) => padT + ((pos - 1) / Math.max(1, maxPos - 1)) * plotH;

    const wrap = el('div', 'rc-chart-wrap');
    const chart = svgEl(wrap, 'svg', {
      class: 'rc-chart',
      viewBox: `0 0 ${W} ${H}`,
      role: 'img',
      'aria-label': 'Evolução de posições ao longo da corrida',
    });

    // Horizontal gridlines for key positions (P1, P5, P10, P15, P20/max)
    const posTicks = [1, 5, 10, 15, maxPos].filter((v, i, a) => v <= maxPos && a.indexOf(v) === i);
    for (const p of posTicks) {
      const y = yOf(p);
      svgEl(chart, 'line', {
        x1: padL, x2: W - padR, y1: y.toFixed(1), y2: y.toFixed(1),
        stroke: p === 10 ? '#3f3f46' : '#26262a',
        'stroke-width': 1,
        'stroke-dasharray': p === 10 ? '3 3' : null,
      });
      svgEl(chart, 'text', {
        x: padL - 6, y: (y + 3.5).toFixed(1),
        'text-anchor': 'end', 'font-size': 10,
      }, `P${p}`);
    }

    // X-axis time ticks
    const xTicks = 5;
    for (let i = 0; i <= xTicks; i++) {
      const ts = tMin + ((tMax - tMin) * i) / xTicks;
      const x = xOf(ts);
      svgEl(chart, 'text', {
        x: x.toFixed(1),
        y: H - 5,
        'text-anchor': i === 0 ? 'start' : i === xTicks ? 'end' : 'middle',
        'font-size': 10,
      }, fmtTime(new Date(ts).toISOString(), false));
    }

    function buildStepPath(list) {
      if (!list || list.length === 0) return '';
      let d = `M${xOf(list[0].ts).toFixed(1)} ${yOf(list[0].pos).toFixed(1)}`;
      for (let i = 1; i < list.length; i++) {
        const x = xOf(list[i].ts).toFixed(1);
        const y = yOf(list[i].pos).toFixed(1);
        d += ` L${x} ${y}`;
      }
      return d;
    }

    // 1) Background drivers (very subtle context lines)
    for (const [dNum, list] of seriesByDriver.entries()) {
      if (dNum === selNum || highlightSet.has(dNum)) continue;
      svgEl(chart, 'path', {
        d: buildStepPath(list),
        fill: 'none',
        stroke: '#52525b',
        'stroke-opacity': 0.22,
        'stroke-width': 1,
      });
    }

    // 2) Top-3 & teammate subtle lines + right-edge labels
    const usedLabelYs = [];
    function safeLabelY(rawY) {
      let y = rawY;
      for (const prev of usedLabelYs) {
        if (Math.abs(y - prev) < 11) {
          y = prev + 11;
        }
      }
      y = Math.max(padT + 4, Math.min(padT + plotH, y));
      usedLabelYs.push(y);
      return y;
    }

    for (const dNum of highlightSet) {
      const list = seriesByDriver.get(dNum);
      if (!list || list.length === 0) continue;
      const info = getDriverInfo(driverIndex, dNum);
      const isTeammate = dNum === teammateNum;
      svgEl(chart, 'path', {
        d: buildStepPath(list),
        fill: 'none',
        stroke: info.teamColour,
        'stroke-opacity': isTeammate ? 0.65 : 0.48,
        'stroke-width': isTeammate ? 1.5 : 1.25,
        'stroke-dasharray': isTeammate ? '4 3' : null,
      });
      const last = list[list.length - 1];
      const ly = safeLabelY(yOf(last.pos));
      svgEl(chart, 'text', {
        x: W - padR + 6,
        y: (ly + 3.5).toFixed(1),
        'font-size': 9.5,
        fill: info.teamColour,
        'fill-opacity': 0.85,
      }, `P${last.pos} ${info.acronym}`);
    }

    // 3) Selected driver prominent line in #ff5045
    const selList = selNum != null ? seriesByDriver.get(selNum) : null;
    if (selList && selList.length > 0) {
      svgEl(chart, 'path', {
        d: buildStepPath(selList),
        fill: 'none',
        stroke: COLOR_RED,
        'stroke-width': 2.5,
        'stroke-linejoin': 'round',
        'stroke-linecap': 'round',
      });
      const first = selList[0];
      const last = selList[selList.length - 1];
      svgEl(chart, 'circle', {
        cx: xOf(first.ts).toFixed(1), cy: yOf(first.pos).toFixed(1), r: 3,
        fill: COLOR_RED, stroke: '#101012', 'stroke-width': 1,
      });
      svgEl(chart, 'circle', {
        cx: xOf(last.ts).toFixed(1), cy: yOf(last.pos).toFixed(1), r: 3.6,
        fill: COLOR_RED, stroke: '#ffffff', 'stroke-width': 1.2,
      });
      const ly = safeLabelY(yOf(last.pos));
      svgEl(chart, 'text', {
        x: W - padR + 6,
        y: (ly + 3.5).toFixed(1),
        'font-size': 10.5,
        'font-weight': 700,
        fill: COLOR_RED,
      }, `P${last.pos} ${selInfo.acronym}`);
    }

    panel.appendChild(wrap);

    // Legend footer
    const legend = el('div', 'rc-legend');
    const selItem = el('span', 'rc-legend-item');
    const selSw = el('span', 'rc-legend-swatch');
    selSw.style.color = COLOR_RED;
    selItem.appendChild(selSw);
    selItem.appendChild(document.createTextNode(`${selInfo.acronym} (selecionado)`));
    legend.appendChild(selItem);

    if (teammateNum != null && seriesByDriver.has(teammateNum)) {
      const tmInfo = getDriverInfo(driverIndex, teammateNum);
      const tmItem = el('span', 'rc-legend-item');
      const tmSw = el('span', 'rc-legend-swatch');
      tmSw.style.color = tmInfo.teamColour;
      tmItem.appendChild(tmSw);
      tmItem.appendChild(document.createTextNode(`${tmInfo.acronym} (companheiro)`));
      legend.appendChild(tmItem);
    }
    if (top3Nums.length > 0) {
      const topItem = el('span', 'rc-legend-item');
      topItem.appendChild(document.createTextNode('Top 3 destacado · Demais em cinza'));
      legend.appendChild(topItem);
    }
    panel.appendChild(legend);

    return panel;
  }

  function renderIntervalsPanel(intervals, selectedDriver, driverIndex) {
    const panel = el('section', 'rc-panel rc-intervals-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Intervalos & Zona de DRS'));

    const selNum = toNum(selectedDriver);
    const selInfo = getDriverInfo(driverIndex, selNum);
    const driverRows = sortByTime(
      (Array.isArray(intervals) ? intervals : []).filter((r) => toNum(r.driver) === selNum)
    );

    const kpiRow = el('div', 'rc-kpi-row');
    if (driverRows.length > 0) {
      const latest = driverRows[driverRows.length - 1];
      const gapText = fmtGap(latest.gapRaw, latest.gapS, toNum(latest.gapS) === 0);
      const intText = fmtGap(latest.intervalRaw, latest.intervalS, false);
      const validInts = driverRows.map((r) => toNum(r.intervalS)).filter((v) => v != null && v >= 0);
      const drsCount = validInts.filter((v) => v > 0 && v <= 1.0).length;
      const drsPct = validInts.length > 0 ? (drsCount / validInts.length) * 100 : 0;

      kpiRow.appendChild(createKpi('Gap líder', gapText));
      kpiRow.appendChild(createKpi('Intervalo', intText));
      kpiRow.appendChild(createKpi('Em DRS', `${fmtNum(drsPct, 0)}%`, drsPct > 0 ? 'rc-gain' : 'rc-dim'));
    }
    head.appendChild(kpiRow);
    panel.appendChild(head);

    const plotPoints = driverRows
      .map((r) => ({ ts: parseTs(r.recordedAt), v: toNum(r.intervalS) }))
      .filter((p) => p.ts != null && p.v != null && p.v >= 0);

    if (plotPoints.length < 2) {
      const note = driverRows.length > 0
        ? `${selInfo.acronym} sem série de intervalo para o carro à frente (líder ou dados insuficientes).`
        : 'Intervalos e zona de DRS disponíveis apenas em sessões de Corrida / Sprint.';
      panel.appendChild(createEmptyBox(note));
      return panel;
    }

    const tMin = plotPoints[0].ts;
    const tMax = Math.max(plotPoints[plotPoints.length - 1].ts, tMin + 1);

    // Use 95th percentile cap (min 3s, max 12s) so DRS band (< 1.0s) stays clearly readable
    const sortedVals = plotPoints.map((p) => p.v).sort((a, b) => a - b);
    const p95 = sortedVals[Math.min(sortedVals.length - 1, Math.floor(sortedVals.length * 0.95))];
    const yMax = Math.max(3, Math.min(12, Math.ceil(p95 + 0.5)));

    const W = 560;
    const H = 190;
    const padL = 42;
    const padR = 14;
    const padT = 12;
    const padB = 24;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xOf = (ts) => padL + ((ts - tMin) / (tMax - tMin)) * plotW;
    const yOf = (val) => padT + plotH - (Math.min(val, yMax) / yMax) * plotH;

    const wrap = el('div', 'rc-chart-wrap');
    const chart = svgEl(wrap, 'svg', {
      class: 'rc-chart',
      viewBox: `0 0 ${W} ${H}`,
      role: 'img',
      'aria-label': `Intervalo de ${selInfo.acronym} para o carro à frente com zona de DRS destacada`,
    });

    // Shaded DRS zone (0 to 1.0s)
    const yDrs = yOf(1.0);
    const yZero = yOf(0);
    svgEl(chart, 'rect', {
      x: padL,
      y: yDrs.toFixed(1),
      width: plotW,
      height: Math.max(0, yZero - yDrs).toFixed(1),
      fill: 'rgba(94, 230, 160, 0.14)',
    });

    // Horizontal gridlines
    const yTickVals = [0, 1, Math.round(yMax / 2), yMax].filter((v, i, a) => v <= yMax && a.indexOf(v) === i);
    for (const v of yTickVals) {
      const y = yOf(v);
      const isDrsLine = v === 1;
      svgEl(chart, 'line', {
        x1: padL, x2: W - padR, y1: y.toFixed(1), y2: y.toFixed(1),
        stroke: isDrsLine ? COLOR_GAIN : '#2b2b30',
        'stroke-width': isDrsLine ? 1.1 : 1,
        'stroke-dasharray': isDrsLine ? '4 3' : null,
      });
      svgEl(chart, 'text', {
        x: padL - 6, y: (y + 3.5).toFixed(1),
        'text-anchor': 'end', 'font-size': 10,
        fill: isDrsLine ? COLOR_GAIN : COLOR_DIM,
      }, `${fmtNum(v, 1)}s`);
    }

    // DRS label inside shaded band
    svgEl(chart, 'text', {
      x: W - padR - 4,
      y: (yDrs + 11).toFixed(1),
      'text-anchor': 'end',
      'font-size': 9.5,
      fill: COLOR_GAIN,
    }, 'ZONA DRS < 1,0 s');

    // X-axis time ticks
    const xTicks = 4;
    for (let i = 0; i <= xTicks; i++) {
      const ts = tMin + ((tMax - tMin) * i) / xTicks;
      svgEl(chart, 'text', {
        x: xOf(ts).toFixed(1),
        y: H - 5,
        'text-anchor': i === 0 ? 'start' : i === xTicks ? 'end' : 'middle',
        'font-size': 10,
      }, fmtTime(new Date(ts).toISOString(), false));
    }

    // Interval polyline
    let d = '';
    for (let i = 0; i < plotPoints.length; i++) {
      const p = plotPoints[i];
      d += `${i === 0 ? 'M' : 'L'}${xOf(p.ts).toFixed(1)} ${yOf(p.v).toFixed(1)} `;
    }
    svgEl(chart, 'path', {
      d: d.trim(),
      fill: 'none',
      stroke: COLOR_RED,
      'stroke-width': 2,
      'stroke-linejoin': 'round',
    });

    panel.appendChild(wrap);

    const foot = el('div', 'rc-chart-foot');
    foot.appendChild(el('span', null, `Piloto: ${selInfo.acronym}`));
    foot.appendChild(el('span', null, `Escala limitada a ${fmtNum(yMax, 0)} s para leitura da faixa DRS`));
    panel.appendChild(foot);

    return panel;
  }

  function renderOvertakesPanel(overtakes, selectedDriver, driverIndex) {
    const panel = el('section', 'rc-panel rc-overtakes-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Ultrapassagens'));

    const allEvents = sortByTime(overtakes).reverse(); // newest first
    const selNum = toNum(selectedDriver);
    const selInfo = getDriverInfo(driverIndex, selNum);

    const madeCount = selNum != null
      ? allEvents.filter((o) => toNum(o.overtaking) === selNum).length
      : 0;
    const sufferedCount = selNum != null
      ? allEvents.filter((o) => toNum(o.overtaken) === selNum).length
      : 0;
    const net = madeCount - sufferedCount;

    const kpiRow = el('div', 'rc-kpi-row');
    if (allEvents.length > 0 && selNum != null) {
      kpiRow.appendChild(createKpi('Feitas', `+${madeCount}`, madeCount > 0 ? 'rc-gain' : 'rc-dim'));
      kpiRow.appendChild(createKpi('Sofridas', `-${sufferedCount}`, sufferedCount > 0 ? 'rc-loss' : 'rc-dim'));
      kpiRow.appendChild(
        createKpi('Saldo', net > 0 ? `+${net}` : String(net), net > 0 ? 'rc-gain' : net < 0 ? 'rc-loss' : 'rc-dim')
      );
    }
    head.appendChild(kpiRow);
    panel.appendChild(head);

    if (allEvents.length === 0) {
      panel.appendChild(createEmptyBox('Nenhuma ultrapassagem registrada nesta sessão.'));
      return panel;
    }

    let mode = selNum != null && (madeCount > 0 || sufferedCount > 0) ? 'driver' : 'all';

    const pillsWrap = el('div', 'rc-pills');
    pillsWrap.setAttribute('role', 'group');
    pillsWrap.setAttribute('aria-label', 'Filtrar ultrapassagens');

    const listEl = el('div', 'rc-overtakes-list');
    const buttons = [];

    function renderFeed() {
      listEl.replaceChildren();
      const rows = mode === 'driver' && selNum != null
        ? allEvents.filter((o) => toNum(o.overtaking) === selNum || toNum(o.overtaken) === selNum)
        : allEvents;

      if (rows.length === 0) {
        listEl.appendChild(createEmptyBox(`Nenhuma ultrapassagem envolvendo ${selInfo.acronym}.`));
        return;
      }

      for (const ov of rows) {
        const attacker = toNum(ov.overtaking);
        const defender = toNum(ov.overtaken);
        const isMade = selNum != null && attacker === selNum;
        const isSuffered = selNum != null && defender === selNum;
        const rowCls = isMade
          ? 'rc-overtake-row rc-overtake-row--made'
          : isSuffered
            ? 'rc-overtake-row rc-overtake-row--suffered'
            : 'rc-overtake-row';

        const row = el('div', rowCls);
        row.appendChild(el('span', 'rc-rc-time', fmtTime(ov.recordedAt, true)));
        row.appendChild(el('span', 'rc-overtake-pos', toNum(ov.position) != null ? `P${toNum(ov.position)}` : '—'));

        const pair = el('div', 'rc-overtake-pair');
        pair.appendChild(createDriverChip(getDriverInfo(driverIndex, attacker), true));
        pair.appendChild(el('span', 'rc-overtake-arrow', '→'));
        pair.appendChild(createDriverChip(getDriverInfo(driverIndex, defender), true));
        row.appendChild(pair);

        listEl.appendChild(row);
      }
    }

    const filterDefs = [
      { id: 'driver', label: selNum != null ? `Piloto (${selInfo.acronym})` : 'Piloto' },
      { id: 'all', label: `Todas (${allEvents.length})` },
    ];

    for (const f of filterDefs) {
      const btn = el('button', 'rc-pill', f.label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', f.id === mode ? 'true' : 'false');
      btn.addEventListener('click', () => {
        mode = f.id;
        for (const [id, b] of buttons) {
          b.setAttribute('aria-pressed', id === mode ? 'true' : 'false');
        }
        renderFeed();
      });
      buttons.push([f.id, btn]);
      pillsWrap.appendChild(btn);
    }

    panel.appendChild(pillsWrap);
    panel.appendChild(listEl);
    renderFeed();

    return panel;
  }

  function renderRaceTab(containerEl, state) {
    if (!containerEl) return;
    containerEl.replaceChildren();

    const safeState = state || {};
    const session = safeState.session || {};
    const rc = safeState.raceContext || {};
    const selectedDriver = safeState.selectedDriver;
    const driverIndex = buildDriverIndex(session);

    const grid = el('div', 'rc-race-grid');
    grid.appendChild(renderWeatherChartPanel(rc.weather));
    grid.appendChild(renderRaceControlPanel(rc.raceControl, selectedDriver, driverIndex));
    grid.appendChild(
      renderPositionsPanel(rc.positions, rc.startingGrid, rc.results, selectedDriver, driverIndex, session)
    );
    grid.appendChild(renderIntervalsPanel(rc.intervals, selectedDriver, driverIndex));
    grid.appendChild(renderOvertakesPanel(rc.overtakes, selectedDriver, driverIndex));

    containerEl.appendChild(grid);
  }

  /* ── 4. renderStandingsTab(containerEl, state) ──────────────────────────── */

  function renderQualifyingTable(qualifying, results, selectedDriver, driverIndex) {
    const selNum = toNum(selectedDriver);
    const byDriver = new Map();

    for (const q of qualifying) {
      const dNum = toNum(q.driver);
      if (dNum == null) continue;
      let entry = byDriver.get(dNum);
      if (!entry) {
        entry = { driver: dNum, q1: null, q2: null, q3: null, gapRaw: null, gapS: null };
        byDriver.set(dNum, entry);
      }
      const phase = String(q.phase || '').trim().toUpperCase();
      const dur = toNum(q.durationS);
      if (phase === 'Q1' || phase === 'SQ1' || phase === '1') entry.q1 = dur;
      else if (phase === 'Q2' || phase === 'SQ2' || phase === '2') entry.q2 = dur;
      else if (phase === 'Q3' || phase === 'SQ3' || phase === '3') entry.q3 = dur;

      if (q.gapRaw != null && String(q.gapRaw).trim() !== '') entry.gapRaw = q.gapRaw;
      if (toNum(q.gapS) != null) entry.gapS = toNum(q.gapS);
    }

    const resPosMap = new Map();
    const resGapMap = new Map();
    for (const r of (Array.isArray(results) ? results : [])) {
      const dNum = toNum(r.driver);
      if (dNum == null) continue;
      if (toNum(r.position) != null) resPosMap.set(dNum, toNum(r.position));
      resGapMap.set(dNum, { gapRaw: r.gapRaw, gapS: toNum(r.gapS) });
    }

    const rows = [...byDriver.values()].sort((a, b) => {
      const pa = resPosMap.has(a.driver) ? resPosMap.get(a.driver) : 999;
      const pb = resPosMap.has(b.driver) ? resPosMap.get(b.driver) : 999;
      if (pa !== pb) return pa - pb;
      // Fallback: Q3 > Q2 > Q1, then faster time
      const rankA = a.q3 != null ? 3 : a.q2 != null ? 2 : a.q1 != null ? 1 : 0;
      const rankB = b.q3 != null ? 3 : b.q2 != null ? 2 : b.q1 != null ? 1 : 0;
      if (rankA !== rankB) return rankB - rankA;
      const bestA = a.q3 ?? a.q2 ?? a.q1 ?? Infinity;
      const bestB = b.q3 ?? b.q2 ?? b.q1 ?? Infinity;
      return bestA - bestB;
    });

    const poleTime = rows[0] ? (rows[0].q3 ?? rows[0].q2 ?? rows[0].q1) : null;

    const scroll = el('div', 'rc-table-scroll');
    const table = el('table', 'rc-table');
    const thead = el('thead');
    const headRow = el('tr');
    const headers = [
      { text: 'Pos', left: true },
      { text: 'Piloto', left: true },
      { text: 'Equipe', left: true },
      { text: 'Q1', left: false },
      { text: 'Q2', left: false },
      { text: 'Q3', left: false },
      { text: 'Gap', left: false },
    ];
    for (const h of headers) {
      headRow.appendChild(el('th', h.left ? 'rc-col-left' : null, h.text));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el('tbody');
    rows.forEach((row, idx) => {
      const tr = el('tr', row.driver === selNum ? 'rc-row-selected' : null);
      const pos = resPosMap.has(row.driver) ? resPosMap.get(row.driver) : idx + 1;
      const info = getDriverInfo(driverIndex, row.driver);

      tr.appendChild(el('td', 'rc-col-left rc-pos-cell', String(pos)));

      const driverTd = el('td', 'rc-col-left');
      driverTd.appendChild(createDriverChip(info, false));
      tr.appendChild(driverTd);

      tr.appendChild(el('td', 'rc-col-left rc-dim', info.team || '—'));
      tr.appendChild(el('td', null, fmtDuration(row.q1)));
      tr.appendChild(el('td', null, fmtDuration(row.q2)));
      tr.appendChild(el('td', null, fmtDuration(row.q3)));

      const rGap = resGapMap.get(row.driver);
      let gapText;
      if (pos === 1) {
        gapText = 'Pole';
      } else if (rGap && (rGap.gapRaw != null || rGap.gapS != null)) {
        gapText = fmtGap(rGap.gapRaw, rGap.gapS, false);
      } else if (row.gapRaw != null || row.gapS != null) {
        gapText = fmtGap(row.gapRaw, row.gapS, false);
      } else if (poleTime != null && row.q3 != null) {
        gapText = `+${fmtNum(row.q3 - poleTime, 3)} s`;
      } else {
        gapText = '—';
      }
      tr.appendChild(el('td', pos === 1 ? 'rc-gain' : null, gapText));

      tbody.appendChild(tr);
    });

    table.appendChild(tbody);
    scroll.appendChild(table);
    return scroll;
  }

  function renderResultsTable(results, startingGrid, selectedDriver, driverIndex) {
    const selNum = toNum(selectedDriver);
    const gridMap = new Map();
    for (const g of (Array.isArray(startingGrid) ? startingGrid : [])) {
      const dNum = toNum(g.driver);
      const gPos = toNum(g.position);
      if (dNum != null && gPos != null) gridMap.set(dNum, gPos);
    }
    const showGridDelta = gridMap.size > 0;

    const sorted = [...results].sort((a, b) => {
      const pa = toNum(a.position);
      const pb = toNum(b.position);
      if (pa == null && pb == null) return 0;
      if (pa == null) return 1;
      if (pb == null) return -1;
      return pa - pb;
    });

    const scroll = el('div', 'rc-table-scroll');
    const table = el('table', 'rc-table');
    const thead = el('thead');
    const headRow = el('tr');
    const headers = [
      { text: 'Pos', left: true },
      { text: 'Piloto', left: true },
      { text: 'Equipe', left: true },
      { text: 'Voltas', left: false },
      { text: 'Tempo / Gap', left: false },
      { text: 'Status', left: false },
    ];
    if (showGridDelta) headers.push({ text: 'Grid Δ', left: false });

    for (const h of headers) {
      headRow.appendChild(el('th', h.left ? 'rc-col-left' : null, h.text));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el('tbody');
    sorted.forEach((row, idx) => {
      const dNum = toNum(row.driver);
      const pos = toNum(row.position);
      const info = getDriverInfo(driverIndex, dNum);
      const tr = el('tr', dNum === selNum ? 'rc-row-selected' : null);

      tr.appendChild(el('td', 'rc-col-left rc-pos-cell', pos != null ? String(pos) : '—'));

      const driverTd = el('td', 'rc-col-left');
      driverTd.appendChild(createDriverChip(info, false));
      tr.appendChild(driverTd);

      tr.appendChild(el('td', 'rc-col-left rc-dim', info.team || '—'));
      tr.appendChild(el('td', null, toNum(row.laps) != null ? String(toNum(row.laps)) : '—'));

      const isLeader = pos === 1 || idx === 0;
      let timeOrGap;
      if (row.dsq || row.dns || row.dnf) {
        timeOrGap = row.gapRaw ? String(row.gapRaw) : '—';
      } else if (isLeader && toNum(row.timeS) != null) {
        timeOrGap = fmtDuration(row.timeS);
      } else {
        timeOrGap = fmtGap(row.gapRaw, row.gapS, isLeader);
      }
      tr.appendChild(el('td', null, timeOrGap));

      const statusTd = el('td');
      if (row.dsq) {
        statusTd.appendChild(el('span', 'rc-status-badge rc-status--dsq', 'DSQ'));
      } else if (row.dns) {
        statusTd.appendChild(el('span', 'rc-status-badge rc-status--dns', 'DNS'));
      } else if (row.dnf) {
        statusTd.appendChild(el('span', 'rc-status-badge rc-status--dnf', 'DNF'));
      } else {
        statusTd.appendChild(el('span', 'rc-status--ok', 'OK'));
      }
      tr.appendChild(statusTd);

      if (showGridDelta) {
        const gPos = dNum != null ? gridMap.get(dNum) : null;
        if (gPos != null && pos != null && !row.dnf && !row.dns && !row.dsq) {
          const delta = gPos - pos;
          const text = delta > 0 ? `+${delta}` : delta < 0 ? String(delta) : '0';
          const cls = delta > 0 ? 'rc-gain' : delta < 0 ? 'rc-loss' : 'rc-dim';
          tr.appendChild(el('td', cls, text));
        } else {
          tr.appendChild(el('td', 'rc-dim', '—'));
        }
      }

      tbody.appendChild(tr);
    });

    table.appendChild(tbody);
    scroll.appendChild(table);
    return scroll;
  }

  function renderChampionshipDriversPanel(champDrivers, selectedDriver, driverIndex) {
    const panel = el('section', 'rc-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Campeonato de Pilotos'));
    head.appendChild(el('span', 'rc-panel-meta', `${champDrivers.length} pilotos`));
    panel.appendChild(head);

    if (champDrivers.length === 0) {
      panel.appendChild(createEmptyBox('Classificação de pilotos indisponível para esta sessão.'));
      return panel;
    }

    const selNum = toNum(selectedDriver);
    const sorted = [...champDrivers].sort((a, b) => {
      const pa = toNum(a.posCurrent);
      const pb = toNum(b.posCurrent);
      if (pa != null && pb != null && pa !== pb) return pa - pb;
      return (toNum(b.ptsCurrent) || 0) - (toNum(a.ptsCurrent) || 0);
    });

    const scroll = el('div', 'rc-table-scroll');
    const table = el('table', 'rc-table');
    const thead = el('thead');
    const headRow = el('tr');
    for (const [text, left] of [
      ['Pos', true],
      ['Piloto', true],
      ['Antes', false],
      ['Depois', false],
      ['Ganho', false],
      ['Δ Pos', false],
    ]) {
      headRow.appendChild(el('th', left ? 'rc-col-left' : null, text));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el('tbody');
    sorted.forEach((row, idx) => {
      const dNum = toNum(row.driver);
      const info = getDriverInfo(driverIndex, dNum);
      const tr = el('tr', dNum === selNum ? 'rc-row-selected' : null);

      const posCur = toNum(row.posCurrent) ?? idx + 1;
      const posStart = toNum(row.posStart);
      const ptsStart = toNum(row.ptsStart);
      const ptsCur = toNum(row.ptsCurrent);
      const ptsGain = ptsStart != null && ptsCur != null ? ptsCur - ptsStart : null;
      const posDelta = posStart != null && posCur != null ? posStart - posCur : null;

      tr.appendChild(el('td', 'rc-col-left rc-pos-cell', String(posCur)));
      const driverTd = el('td', 'rc-col-left');
      driverTd.appendChild(createDriverChip(info, true));
      tr.appendChild(driverTd);

      tr.appendChild(el('td', 'rc-dim', fmtNum(ptsStart, 0)));
      tr.appendChild(el('td', null, fmtNum(ptsCur, 0)));
      tr.appendChild(
        el(
          'td',
          ptsGain != null && ptsGain > 0 ? 'rc-gain' : 'rc-dim',
          ptsGain != null ? (ptsGain > 0 ? `+${fmtNum(ptsGain, 0)}` : fmtNum(ptsGain, 0)) : '—'
        )
      );

      let deltaText = '—';
      let deltaCls = 'rc-dim';
      if (posDelta != null && posDelta > 0) {
        deltaText = `▲${posDelta}`;
        deltaCls = 'rc-gain';
      } else if (posDelta != null && posDelta < 0) {
        deltaText = `▼${Math.abs(posDelta)}`;
        deltaCls = 'rc-loss';
      }
      tr.appendChild(el('td', deltaCls, deltaText));

      tbody.appendChild(tr);
    });

    table.appendChild(tbody);
    scroll.appendChild(table);
    panel.appendChild(scroll);
    return panel;
  }

  function renderChampionshipTeamsPanel(champTeams, driverIndex) {
    const panel = el('section', 'rc-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Campeonato de Construtores'));
    head.appendChild(el('span', 'rc-panel-meta', `${champTeams.length} equipes`));
    panel.appendChild(head);

    if (champTeams.length === 0) {
      panel.appendChild(createEmptyBox('Classificação de construtores indisponível para esta sessão.'));
      return panel;
    }

    const sorted = [...champTeams].sort((a, b) => {
      const pa = toNum(a.posCurrent);
      const pb = toNum(b.posCurrent);
      if (pa != null && pb != null && pa !== pb) return pa - pb;
      return (toNum(b.ptsCurrent) || 0) - (toNum(a.ptsCurrent) || 0);
    });

    const scroll = el('div', 'rc-table-scroll');
    const table = el('table', 'rc-table');
    const thead = el('thead');
    const headRow = el('tr');
    for (const [text, left] of [
      ['Pos', true],
      ['Equipe', true],
      ['Antes', false],
      ['Depois', false],
      ['Ganho', false],
      ['Δ Pos', false],
    ]) {
      headRow.appendChild(el('th', left ? 'rc-col-left' : null, text));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el('tbody');
    sorted.forEach((row, idx) => {
      const tr = el('tr');
      const posCur = toNum(row.posCurrent) ?? idx + 1;
      const posStart = toNum(row.posStart);
      const ptsStart = toNum(row.ptsStart);
      const ptsCur = toNum(row.ptsCurrent);
      const ptsGain = ptsStart != null && ptsCur != null ? ptsCur - ptsStart : null;
      const posDelta = posStart != null && posCur != null ? posStart - posCur : null;
      const teamName = row.team || '—';
      const color = driverIndex.teamColor.get(teamName) || '#8a8a93';

      tr.appendChild(el('td', 'rc-col-left rc-pos-cell', String(posCur)));

      const teamTd = el('td', 'rc-col-left');
      const chip = el('span', 'rc-driver-chip');
      const bar = el('span', 'rc-team-bar');
      bar.style.backgroundColor = color;
      chip.appendChild(bar);
      chip.appendChild(el('span', 'rc-driver-acr', teamName));
      teamTd.appendChild(chip);
      tr.appendChild(teamTd);

      tr.appendChild(el('td', 'rc-dim', fmtNum(ptsStart, 0)));
      tr.appendChild(el('td', null, fmtNum(ptsCur, 0)));
      tr.appendChild(
        el(
          'td',
          ptsGain != null && ptsGain > 0 ? 'rc-gain' : 'rc-dim',
          ptsGain != null ? (ptsGain > 0 ? `+${fmtNum(ptsGain, 0)}` : fmtNum(ptsGain, 0)) : '—'
        )
      );

      let deltaText = '—';
      let deltaCls = 'rc-dim';
      if (posDelta != null && posDelta > 0) {
        deltaText = `▲${posDelta}`;
        deltaCls = 'rc-gain';
      } else if (posDelta != null && posDelta < 0) {
        deltaText = `▼${Math.abs(posDelta)}`;
        deltaCls = 'rc-loss';
      }
      tr.appendChild(el('td', deltaCls, deltaText));

      tbody.appendChild(tr);
    });

    table.appendChild(tbody);
    scroll.appendChild(table);
    panel.appendChild(scroll);
    return panel;
  }

  function renderStandingsTab(containerEl, state) {
    if (!containerEl) return;
    containerEl.replaceChildren();

    const safeState = state || {};
    const session = safeState.session || {};
    const rc = safeState.raceContext || {};
    const selectedDriver = safeState.selectedDriver;
    const driverIndex = buildDriverIndex(session);

    const qualifying = Array.isArray(rc.qualifying) ? rc.qualifying : [];
    const results = Array.isArray(rc.results) ? rc.results : [];
    const startingGrid = Array.isArray(rc.startingGrid) ? rc.startingGrid : [];
    const champDrivers = Array.isArray(rc.championshipDrivers) ? rc.championshipDrivers : [];
    const champTeams = Array.isArray(rc.championshipTeams) ? rc.championshipTeams : [];

    const root = el('div', 'rc-standings');

    // Session Classification Panel
    const classPanel = el('section', 'rc-panel');
    const head = el('div', 'rc-panel-head');
    head.appendChild(el('h2', 'rc-panel-title', 'Classificação da Sessão'));
    const metaLabel = [session.sessionName, session.sessionType].filter(Boolean).join(' · ');
    if (metaLabel) {
      head.appendChild(el('span', 'rc-panel-meta', metaLabel));
    }
    classPanel.appendChild(head);

    if (qualifying.length > 0) {
      classPanel.appendChild(renderQualifyingTable(qualifying, results, selectedDriver, driverIndex));
    } else if (results.length > 0) {
      classPanel.appendChild(renderResultsTable(results, startingGrid, selectedDriver, driverIndex));
    } else {
      classPanel.appendChild(createEmptyBox('Classificação oficial ainda não disponível para esta sessão.'));
    }
    root.appendChild(classPanel);

    // Championship Drivers & Constructors side-by-side
    if (champDrivers.length > 0 || champTeams.length > 0) {
      const champGrid = el('div', 'rc-champ-grid');
      champGrid.appendChild(renderChampionshipDriversPanel(champDrivers, selectedDriver, driverIndex));
      champGrid.appendChild(renderChampionshipTeamsPanel(champTeams, driverIndex));
      root.appendChild(champGrid);
    }

    containerEl.appendChild(root);
  }

  /* ── Module Export ──────────────────────────────────────────────────────── */

  window.F1Modules = window.F1Modules || {};
  window.F1Modules.race = {
    renderWeatherBar,
    renderWindOverlay,
    renderRaceTab,
    renderStandingsTab,
  };
})();
