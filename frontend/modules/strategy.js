/* Vertical 3: Tyre Strategy, Pit Stops & Engineering Estimates
 * Self-contained frontend module exporting window.F1Modules.strategy = { render }.
 */
(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const DEFAULT_PIT_LOSS_S = 22.0;

  const COMPOUNDS = {
    SOFT: { key: 'SOFT', short: 'S', label: 'Macio', bg: '#ff3b30', fg: '#ffffff', darkText: false },
    MEDIUM: { key: 'MEDIUM', short: 'M', label: 'Médio', bg: '#ffd60a', fg: '#111111', darkText: true },
    HARD: { key: 'HARD', short: 'H', label: 'Duro', bg: '#e5e5ea', fg: '#111111', darkText: true },
    INTERMEDIATE: { key: 'INTERMEDIATE', short: 'I', label: 'Inter', bg: '#34c759', fg: '#111111', darkText: true },
    WET: { key: 'WET', short: 'W', label: 'Chuva', bg: '#0a84ff', fg: '#ffffff', darkText: false },
    UNKNOWN: { key: 'UNKNOWN', short: '?', label: 'Desc.', bg: '#636366', fg: '#ffffff', darkText: false }
  };

  // Per-container UI state (preserves pit filter across re-renders)
  const uiStateMap = new WeakMap();

  function getUiState(containerEl) {
    let s = uiStateMap.get(containerEl);
    if (!s) {
      s = { pitFilter: 'all' }; // 'all' | 'selected'
      uiStateMap.set(containerEl, s);
    }
    return s;
  }

  /* ---------- Safe Formatting & Math Helpers ---------- */

  function toNum(v) {
    if (v === null || v === undefined || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function toInt(v) {
    const n = toNum(v);
    return n === null ? null : Math.trunc(n);
  }

  function fmtNum(n, decimals) {
    const d = decimals || 0;
    const v = toNum(n);
    if (v === null) return '—';
    return v.toLocaleString('pt-BR', {
      minimumFractionDigits: d,
      maximumFractionDigits: d
    });
  }

  function fmtSigned(n, decimals) {
    const d = decimals === undefined ? 3 : decimals;
    const v = toNum(n);
    if (v === null) return '—';
    const prefix = v > 0 ? '+' : '';
    return prefix + fmtNum(v, d);
  }

  function fmtSec(n, decimals) {
    const d = decimals === undefined ? 1 : decimals;
    const v = toNum(n);
    if (v === null) return '—';
    return fmtNum(v, d) + ' s';
  }

  function fmtLapTime(sec) {
    const v = toNum(sec);
    if (v === null || v <= 0) return '—';
    const ms = Math.round(v * 1000);
    const mins = Math.floor(ms / 60000);
    const remSec = Math.floor((ms % 60000) / 1000);
    const remMs = ms % 1000;
    if (mins > 0) {
      return mins + ':' + String(remSec).padStart(2, '0') + ',' + String(remMs).padStart(3, '0');
    }
    return remSec + ',' + String(remMs).padStart(3, '0') + ' s';
  }

  function fmtAxisTime(sec) {
    const v = toNum(sec);
    if (v === null || v <= 0) return '—';
    const mins = Math.floor(v / 60);
    const rem = v - mins * 60;
    if (mins > 0) {
      const whole = Math.floor(rem);
      const tenths = Math.round((rem - whole) * 10);
      const adjWhole = tenths === 10 ? whole + 1 : whole;
      const adjTenths = tenths === 10 ? 0 : tenths;
      return mins + ':' + String(adjWhole).padStart(2, '0') + ',' + adjTenths;
    }
    return fmtNum(v, 1) + 's';
  }

  function normalizeCompound(raw) {
    const s = String(raw || '').trim().toUpperCase();
    if (s === 'SOFT' || s === 'S') return COMPOUNDS.SOFT;
    if (s === 'MEDIUM' || s === 'M') return COMPOUNDS.MEDIUM;
    if (s === 'HARD' || s === 'H') return COMPOUNDS.HARD;
    if (s === 'INTERMEDIATE' || s === 'INTER' || s === 'I') return COMPOUNDS.INTERMEDIATE;
    if (s === 'WET' || s === 'FULL WET' || s === 'W') return COMPOUNDS.WET;
    return COMPOUNDS.UNKNOWN;
  }

  function safeHexColor(raw, fallback) {
    const fb = fallback || '#636366';
    if (!raw || typeof raw !== 'string') return fb;
    const trimmed = raw.trim();
    if (/^#[0-9a-fA-F]{3,8}$/.test(trimmed)) return trimmed;
    if (/^[0-9a-fA-F]{6}$/.test(trimmed) || /^[0-9a-fA-F]{3}$/.test(trimmed)) {
      return '#' + trimmed;
    }
    return fb;
  }

  function median(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function linearRegression(points) {
    const n = points.length;
    if (n < 2) return null;
    let sumX = 0;
    let sumY = 0;
    for (let i = 0; i < n; i++) {
      sumX += points[i].x;
      sumY += points[i].y;
    }
    const meanX = sumX / n;
    const meanY = sumY / n;
    let num = 0;
    let den = 0;
    for (let i = 0; i < n; i++) {
      const dx = points[i].x - meanX;
      num += dx * (points[i].y - meanY);
      den += dx * dx;
    }
    if (den <= 0) return null;
    const slope = num / den;
    const intercept = meanY - slope * meanX;
    return { slope, intercept };
  }

  function parseTimestamp(v) {
    if (v === null || v === undefined || v === '') return null;
    if (typeof v === 'number' && Number.isFinite(v)) return v;
    const ms = Date.parse(String(v));
    return Number.isFinite(ms) ? ms : null;
  }

  /* ---------- Safe DOM Builders (Zero innerHTML) ---------- */

  function el(tag, props, children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'className') {
          node.className = v;
        } else if (k === 'text') {
          node.textContent = String(v);
        } else if (k === 'style' && typeof v === 'object') {
          for (const [sk, sv] of Object.entries(v)) {
            if (sv !== null && sv !== undefined) node.style[sk] = String(sv);
          }
        } else if (k.startsWith('on') && typeof v === 'function') {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (v === true) {
          node.setAttribute(k, '');
        } else {
          node.setAttribute(k, String(v));
        }
      }
    }
    if (children !== undefined && children !== null) {
      const list = Array.isArray(children) ? children : [children];
      for (const child of list) {
        if (child === null || child === undefined || child === false) continue;
        if (typeof child === 'string' || typeof child === 'number') {
          node.appendChild(document.createTextNode(String(child)));
        } else {
          node.appendChild(child);
        }
      }
    }
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== null && v !== undefined) node.setAttribute(k, String(v));
      }
    }
    if (text !== null && text !== undefined) {
      node.textContent = String(text);
    }
    return node;
  }

  /* ---------- Domain Data Normalization ---------- */

  function buildContext(state) {
    const safeState = state && typeof state === 'object' ? state : {};
    const session = safeState.session && typeof safeState.session === 'object' ? safeState.session : {};
    const strategy = safeState.strategy && typeof safeState.strategy === 'object' ? safeState.strategy : {};
    const raceContext = safeState.raceContext && typeof safeState.raceContext === 'object' ? safeState.raceContext : {};

    const selectedDriver = toInt(safeState.selectedDriver);
    const selectedLap = toInt(safeState.selectedLap);
    const onSelectDriver = typeof safeState.onSelectDriver === 'function' ? safeState.onSelectDriver : null;

    const stints = Array.isArray(strategy.stints) ? strategy.stints : [];
    const pitStops = Array.isArray(strategy.pitStops) ? strategy.pitStops : [];
    const laps = Array.isArray(strategy.laps) ? strategy.laps : [];
    const raceControl = Array.isArray(raceContext.raceControl) ? raceContext.raceControl : [];
    const intervals = Array.isArray(raceContext.intervals) ? raceContext.intervals : [];
    const results = Array.isArray(raceContext.results) ? raceContext.results : [];
    const positions = Array.isArray(raceContext.positions) ? raceContext.positions : [];

    // Driver map
    const driverMap = new Map();
    const rawDrivers = Array.isArray(session.drivers) ? session.drivers : [];
    for (const d of rawDrivers) {
      const num = toInt(d && d.number);
      if (num === null) continue;
      driverMap.set(num, {
        number: num,
        name: d.name ? String(d.name) : '#' + num,
        acronym: d.acronym ? String(d.acronym).toUpperCase() : '#' + num,
        team: d.team ? String(d.team) : '',
        teamColour: safeHexColor(d.teamColour, '#636366')
      });
    }

    function ensureDriver(num) {
      const n = toInt(num);
      if (n === null) return null;
      if (!driverMap.has(n)) {
        driverMap.set(n, {
          number: n,
          name: '#' + n,
          acronym: '#' + n,
          team: '',
          teamColour: '#636366'
        });
      }
      return driverMap.get(n);
    }

    for (const s of stints) ensureDriver(s && s.driver);
    for (const p of pitStops) ensureDriver(p && p.driver);
    for (const r of results) ensureDriver(r && r.driver);
    for (const iv of intervals) ensureDriver(iv && iv.driver);
    if (selectedDriver !== null) ensureDriver(selectedDriver);

    // Results map
    const resultMap = new Map();
    for (const r of results) {
      const num = toInt(r && r.driver);
      if (num === null) continue;
      resultMap.set(num, {
        driver: num,
        position: toInt(r.position),
        laps: toInt(r.laps),
        dnf: Boolean(r.dnf),
        dns: Boolean(r.dns),
        dsq: Boolean(r.dsq)
      });
    }

    // Max lap across session
    let maxLap = 0;
    for (const s of stints) {
      const le = toInt(s && s.lapEnd);
      const ls = toInt(s && s.lapStart);
      if (le !== null && le > maxLap) maxLap = le;
      if (ls !== null && ls > maxLap) maxLap = ls;
    }
    for (const l of laps) {
      const ln = toInt(l && l.lap);
      if (ln !== null && ln > maxLap) maxLap = ln;
    }
    for (const r of results) {
      const rl = toInt(r && r.laps);
      if (rl !== null && rl > maxLap) maxLap = rl;
    }
    if (selectedLap !== null && selectedLap > maxLap) maxLap = selectedLap;
    if (maxLap < 1) maxLap = 1;

    // Neutralized laps (SC / VSC / Yellow / Red)
    const neutralizedLaps = detectNeutralizedLaps(raceControl);

    // Average lane duration
    const rawAvgLane = toNum(strategy.avgLaneDuration);
    let computedAvgLane = rawAvgLane !== null && rawAvgLane > 0 ? rawAvgLane : null;
    if (computedAvgLane === null) {
      const validLanes = [];
      for (const p of pitStops) {
        const ld = toNum(p && p.laneDuration);
        if (ld !== null && ld > 0) validLanes.push(ld);
      }
      if (validLanes.length) {
        computedAvgLane = validLanes.reduce((a, b) => a + b, 0) / validLanes.length;
      }
    }

    return {
      session,
      strategy,
      raceContext,
      selectedDriver,
      selectedLap,
      onSelectDriver,
      stints,
      pitStops,
      laps,
      raceControl,
      intervals,
      results,
      positions,
      driverMap,
      resultMap,
      maxLap,
      neutralizedLaps,
      avgLaneDuration: computedAvgLane
    };
  }

  function detectNeutralizedLaps(raceControl) {
    const neutralized = new Set();
    if (!Array.isArray(raceControl) || !raceControl.length) return neutralized;

    const scStartRe = /(safety\s*car\s*deployed|virtual\s*safety\s*car\s*deployed|vsc\s*deployed)/i;
    const scEndRe = /(safety\s*car\s*in\s*this\s*lap|virtual\s*safety\s*car\s*ending|vsc\s*ending|track\s*clear|green\s*light)/i;
    const flagRe = /(safety\s*car|safetycar|vsc|yellow|red)/i;

    const sorted = raceControl
      .map(rc => ({
        lap: toInt(rc && rc.lap),
        category: String((rc && rc.category) || ''),
        flag: String((rc && rc.flag) || ''),
        message: String((rc && rc.message) || '')
      }))
      .filter(rc => rc.lap !== null && rc.lap >= 1)
      .sort((a, b) => a.lap - b.lap);

    let activeStartLap = null;

    for (const rc of sorted) {
      const combined = rc.category + ' ' + rc.flag + ' ' + rc.message;
      if (flagRe.test(combined)) {
        neutralized.add(rc.lap);
      }
      if (scStartRe.test(rc.message)) {
        activeStartLap = rc.lap;
        neutralized.add(rc.lap);
      } else if (activeStartLap !== null && (scEndRe.test(rc.message) || /green/i.test(rc.flag))) {
        if (rc.lap >= activeStartLap && rc.lap - activeStartLap <= 12) {
          for (let l = activeStartLap; l <= rc.lap; l++) {
            neutralized.add(l);
          }
        }
        activeStartLap = null;
      }
    }

    return neutralized;
  }

  function isRaceSession(session) {
    const typeStr = String((session && session.sessionType) || '').trim();
    const nameStr = String((session && session.sessionName) || '').trim();
    const combined = (typeStr + ' ' + nameStr).toLowerCase();
    if (!combined.trim()) return true; // If unspecified, allow if intervals exist
    if (/(practice|quali|shootout|fp[123]|treino|classif)/i.test(combined)) {
      return false;
    }
    if (/(race|sprint|corrida)/i.test(combined)) {
      return true;
    }
    return false;
  }

  /* ---------- Section 1: Timeline de Stints do Grid ---------- */

  function renderStintGantt(ctx) {
    const panel = el('section', { className: 'f1s-panel f1s-panel--full' });

    // Group stints by driver
    const stintsByDriver = new Map();
    const usedCompounds = new Set();
    for (const raw of ctx.stints) {
      const drv = toInt(raw && raw.driver);
      if (drv === null) continue;
      const start = Math.max(1, toInt(raw.lapStart) || 1);
      const end = Math.max(start, toInt(raw.lapEnd) || start);
      const stintNum = toInt(raw.stint) || 1;
      const tyreAge = Math.max(0, toInt(raw.tyreAge) || 0);
      const compound = normalizeCompound(raw.compound);
      usedCompounds.add(compound.key);

      if (!stintsByDriver.has(drv)) stintsByDriver.set(drv, []);
      stintsByDriver.get(drv).push({
        driver: drv,
        stint: stintNum,
        compound,
        lapStart: start,
        lapEnd: end,
        length: end - start + 1,
        tyreAge
      });
    }

    for (const list of stintsByDriver.values()) {
      list.sort((a, b) => a.lapStart - b.lapStart || a.stint - b.stint);
    }

    // Legend
    const legendOrder = ['SOFT', 'MEDIUM', 'HARD', 'INTERMEDIATE', 'WET'];
    const legendKeys = legendOrder.filter(k => usedCompounds.has(k));
    const displayLegendKeys = legendKeys.length ? legendKeys : ['SOFT', 'MEDIUM', 'HARD'];

    const legend = el('div', { className: 'f1s-legend' }, [
      ...displayLegendKeys.map(k => {
        const c = COMPOUNDS[k];
        return el('span', { className: 'f1s-legend-item' }, [
          el('span', { className: 'f1s-dot', style: { backgroundColor: c.bg } }),
          el('span', { text: c.short + ' ' + c.label })
        ]);
      }),
      el('span', { className: 'f1s-meta', text: ctx.maxLap + ' voltas' })
    ]);

    panel.appendChild(
      el('div', { className: 'f1s-head' }, [
        el('div', { className: 'f1s-title-group' }, [
          el('h2', { className: 'f1s-title', text: 'Timeline de Stints do Grid' })
        ]),
        legend
      ])
    );

    // Order drivers
    const allDrivers = Array.from(ctx.driverMap.values());
    if (!allDrivers.length || !ctx.stints.length) {
      panel.appendChild(
        el('div', { className: 'f1s-empty', text: 'Dados de stints indisponíveis para esta sessão.' })
      );
      return panel;
    }

    const hasResults = ctx.resultMap.size > 0;
    allDrivers.sort((a, b) => {
      if (hasResults) {
        const ra = ctx.resultMap.get(a.number);
        const rb = ctx.resultMap.get(b.number);
        const pa = ra && ra.position !== null && ra.position > 0 ? ra.position : 999;
        const pb = rb && rb.position !== null && rb.position > 0 ? rb.position : 999;
        if (pa !== pb) return pa - pb;
        const la = ra && ra.laps !== null ? ra.laps : -1;
        const lb = rb && rb.laps !== null ? rb.laps : -1;
        if (la !== lb) return lb - la;
      }
      return a.number - b.number;
    });

    // Compute lap ticks
    const step = ctx.maxLap <= 20 ? 5 : ctx.maxLap <= 45 ? 10 : 10;
    const ticks = [1];
    for (let l = step; l < ctx.maxLap; l += step) {
      if (ctx.maxLap - l >= 3) ticks.push(l);
    }
    if (ctx.maxLap > 1) ticks.push(ctx.maxLap);

    const wrap = el('div', { className: 'f1s-gantt-wrap' });

    // Sticky lap axis header
    const ticksBox = el('div', { className: 'f1s-gantt-ticks' });
    for (const t of ticks) {
      const pct = t === 1 ? 0 : t === ctx.maxLap ? 100 : ((t - 1) / ctx.maxLap) * 100;
      const cls =
        'f1s-gantt-tick' +
        (t === 1 ? ' f1s-gantt-tick--start' : t === ctx.maxLap ? ' f1s-gantt-tick--end' : '');
      ticksBox.appendChild(
        el('span', { className: cls, style: { left: pct.toFixed(2) + '%' }, text: 'V' + t })
      );
    }

    const hasValidSelectedLap = ctx.selectedLap !== null && ctx.selectedLap >= 1 && ctx.selectedLap <= ctx.maxLap;
    const selectedLapPct = hasValidSelectedLap ? ((ctx.selectedLap - 0.5) / ctx.maxLap) * 100 : null;

    if (selectedLapPct !== null) {
      ticksBox.appendChild(
        el('span', {
          className: 'f1s-gantt-lap-pill',
          style: { left: selectedLapPct.toFixed(2) + '%' },
          text: 'V' + ctx.selectedLap
        })
      );
    }

    wrap.appendChild(
      el('div', { className: 'f1s-gantt-axis' }, [
        el('span', { className: 'f1s-gantt-axis-label', text: hasResults ? 'Pos · Piloto' : 'Piloto' }),
        ticksBox
      ])
    );

    // Rows
    for (const drv of allDrivers) {
      const drvStints = stintsByDriver.get(drv.number) || [];
      const res = ctx.resultMap.get(drv.number);
      const isSelected = ctx.selectedDriver !== null && drv.number === ctx.selectedDriver;

      let posText = '';
      if (hasResults) {
        if (res && res.dsq) posText = 'DSQ';
        else if (res && res.dns) posText = 'DNS';
        else if (res && res.dnf) posText = 'DNF';
        else if (res && res.position !== null && res.position > 0) posText = 'P' + res.position;
        else posText = '—';
      }

      const driverCell = el('div', { className: 'f1s-driver-cell' }, [
        hasResults ? el('span', { className: 'f1s-pos', text: posText }) : null,
        el('span', { className: 'f1s-team-bar', style: { backgroundColor: drv.teamColour } }),
        el('span', { className: 'f1s-acro', text: drv.acronym }),
        el('span', { className: 'f1s-num', text: '#' + drv.number })
      ]);

      const track = el('div', { className: 'f1s-gantt-track' });

      for (const t of ticks) {
        if (t === 1 || t === ctx.maxLap) continue;
        const pct = ((t - 1) / ctx.maxLap) * 100;
        track.appendChild(el('span', { className: 'f1s-gantt-gridline', style: { left: pct.toFixed(2) + '%' } }));
      }

      for (const s of drvStints) {
        const leftPct = ((s.lapStart - 1) / ctx.maxLap) * 100;
        const widthPct = Math.max(1.2, (s.length / ctx.maxLap) * 100);
        const ageTitle = s.tyreAge > 0 ? ' · Pneu usado (+' + s.tyreAge + 'v)' : ' · Pneu novo';
        const tooltip =
          drv.acronym +
          ' · Stint ' +
          s.stint +
          ' · ' +
          s.compound.label +
          ' (' +
          s.compound.key +
          ') · V' +
          s.lapStart +
          '–V' +
          s.lapEnd +
          ' (' +
          s.length +
          'v)' +
          ageTitle;

        const barChildren = [el('span', { text: s.compound.short + ' · ' + s.length + 'v' })];
        if (s.tyreAge > 0 && widthPct >= 7) {
          barChildren.push(el('span', { className: 'f1s-stint-age', text: '+' + s.tyreAge + 'v' }));
        }

        track.appendChild(
          el(
            'div',
            {
              className: 'f1s-stint-bar' + (s.compound.darkText ? ' f1s-stint-bar--dark-text' : ''),
              title: tooltip,
              style: {
                left: leftPct.toFixed(2) + '%',
                width: Math.min(100 - leftPct, widthPct).toFixed(2) + '%',
                backgroundColor: s.compound.bg,
                color: s.compound.fg
              }
            },
            barChildren
          )
        );
      }

      if (selectedLapPct !== null) {
        track.appendChild(
          el('span', { className: 'f1s-gantt-marker', style: { left: selectedLapPct.toFixed(2) + '%' } })
        );
      }

      const rowBtn = el(
        'button',
        {
          type: 'button',
          className: 'f1s-gantt-row' + (isSelected ? ' f1s-gantt-row--selected' : ''),
          'aria-pressed': isSelected ? 'true' : 'false',
          title: drv.name + (drv.team ? ' · ' + drv.team : ''),
          onClick: () => {
            if (ctx.onSelectDriver) ctx.onSelectDriver(drv.number);
          }
        },
        [driverCell, track]
      );

      wrap.appendChild(rowBtn);
    }

    panel.appendChild(wrap);
    return panel;
  }

  /* ---------- Section 2: Degradação Estimada por Stint ---------- */

  function analyzeDriverStints(ctx, driverNumber) {
    if (driverNumber === null) return { stints: [], totalRaw: 0, totalClean: 0, totalExcluded: 0 };

    // Build driver's stint metadata lookup
    const drvStintMeta = ctx.stints
      .filter(s => toInt(s && s.driver) === driverNumber)
      .map(s => ({
        stint: toInt(s.stint) || 1,
        compound: normalizeCompound(s.compound),
        lapStart: toInt(s.lapStart) || 1,
        lapEnd: toInt(s.lapEnd) || 1,
        tyreAge: Math.max(0, toInt(s.tyreAge) || 0)
      }))
      .sort((a, b) => a.lapStart - b.lapStart || a.stint - b.stint);

    function resolveStintForLap(lapObj) {
      const explicit = toInt(lapObj.stint);
      if (explicit !== null) return explicit;
      const ln = toInt(lapObj.lap);
      for (const sm of drvStintMeta) {
        if (ln >= sm.lapStart && ln <= sm.lapEnd) return sm.stint;
      }
      return 1;
    }

    const drvLaps = ctx.laps
      .filter(l => toInt(l && l.driver) === driverNumber)
      .map(l => ({
        lap: toInt(l.lap),
        time: toNum(l.time),
        compound: l.compound ? normalizeCompound(l.compound) : null,
        stint: resolveStintForLap(l),
        pitOut: Boolean(l.pitOut)
      }))
      .filter(l => l.lap !== null && l.lap >= 1 && l.time !== null && l.time > 0)
      .sort((a, b) => a.lap - b.lap);

    const groups = new Map();
    for (const l of drvLaps) {
      if (!groups.has(l.stint)) groups.set(l.stint, []);
      groups.get(l.stint).push(l);
    }

    const analyzed = [];
    let totalClean = 0;
    let totalExcluded = 0;

    const sortedStintNums = Array.from(groups.keys()).sort((a, b) => a - b);
    for (const stintNum of sortedStintNums) {
      const list = groups.get(stintNum);
      const meta = drvStintMeta.find(m => m.stint === stintNum);
      const compound = (meta && meta.compound) || (list[0] && list[0].compound) || COMPOUNDS.UNKNOWN;

      // Pass 1: exclude pit-out and neutralized laps
      const candidates = [];
      for (const item of list) {
        if (item.pitOut || ctx.neutralizedLaps.has(item.lap)) {
          totalExcluded++;
        } else {
          candidates.push(item);
        }
      }

      // Pass 2: exclude extreme outliers (> 107% of stint median)
      const med = median(candidates.map(c => c.time));
      const clean = [];
      for (const item of candidates) {
        if (med !== null && item.time > med * 1.07) {
          totalExcluded++;
        } else {
          clean.push(item);
          totalClean++;
        }
      }

      let regression = null;
      if (clean.length >= 4) {
        regression = linearRegression(clean.map(c => ({ x: c.lap, y: c.time })));
      }

      analyzed.push({
        stint: stintNum,
        compound,
        lapStart: meta ? meta.lapStart : list[0].lap,
        lapEnd: meta ? meta.lapEnd : list[list.length - 1].lap,
        rawCount: list.length,
        clean,
        regression
      });
    }

    return {
      stints: analyzed,
      totalRaw: drvLaps.length,
      totalClean,
      totalExcluded
    };
  }

  function renderDegradationPanel(ctx) {
    const panel = el('section', { className: 'f1s-panel' });
    const drv = ctx.selectedDriver !== null ? ctx.driverMap.get(ctx.selectedDriver) : null;
    const analysis = analyzeDriverStints(ctx, ctx.selectedDriver);

    const drvLabel = drv ? drv.acronym + ' #' + drv.number : 'Nenhum piloto';
    const countMeta =
      analysis.totalRaw > 0
        ? drvLabel + ' · ' + analysis.totalClean + 'v limpas / ' + analysis.totalExcluded + ' excl.'
        : drvLabel;

    panel.appendChild(
      el('div', { className: 'f1s-head' }, [
        el('div', { className: 'f1s-title-group' }, [
          el('h2', { className: 'f1s-title', text: 'Degradação Estimada por Stint' }),
          el('span', { className: 'f1s-badge-est', text: 'ESTIMATIVA' })
        ]),
        el('span', { className: 'f1s-meta', text: countMeta })
      ])
    );

    const allClean = [];
    for (const s of analysis.stints) {
      for (const pt of s.clean) allClean.push(pt);
    }

    if (!allClean.length) {
      panel.appendChild(
        el('div', {
          className: 'f1s-empty',
          text:
            ctx.selectedDriver === null
              ? 'Selecione um piloto para visualizar a degradação por stint.'
              : 'Sem voltas limpas suficientes para estimar degradação deste piloto.'
        })
      );
      return panel;
    }

    // Chart dimensions & bounds
    const W = 620;
    const H = 232;
    const padL = 54;
    const padR = 16;
    const padT = 14;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let minLap = allClean[0].lap;
    let maxLap = allClean[0].lap;
    let minTime = allClean[0].time;
    let maxTime = allClean[0].time;
    for (const pt of allClean) {
      if (pt.lap < minLap) minLap = pt.lap;
      if (pt.lap > maxLap) maxLap = pt.lap;
      if (pt.time < minTime) minTime = pt.time;
      if (pt.time > maxTime) maxTime = pt.time;
    }

    // Ensure non-zero spans
    const lapMin = Math.max(1, minLap - 1);
    const lapMax = Math.max(lapMin + 2, maxLap + 1);
    const timeSpan = Math.max(1.5, maxTime - minTime);
    const yMin = minTime - timeSpan * 0.1;
    const yMax = maxTime + timeSpan * 0.1;

    const xOf = lap => padL + ((lap - lapMin) / (lapMax - lapMin)) * plotW;
    const yOf = sec => padT + plotH - ((sec - yMin) / (yMax - yMin)) * plotH;

    const svg = svgEl('svg', {
      class: 'f1s-svg',
      viewBox: '0 0 ' + W + ' ' + H,
      role: 'img',
      'aria-label': 'Gráfico de tempos de volta e tendência linear de degradação por stint'
    });

    // Horizontal Y gridlines (5 ticks)
    const ySteps = 4;
    for (let i = 0; i <= ySteps; i++) {
      const val = yMin + ((yMax - yMin) * i) / ySteps;
      const y = yOf(val);
      svg.appendChild(
        svgEl('line', {
          x1: padL,
          x2: W - padR,
          y1: y.toFixed(1),
          y2: y.toFixed(1),
          stroke: '#2b2b30',
          'stroke-width': 1
        })
      );
      svg.appendChild(
        svgEl(
          'text',
          {
            x: padL - 6,
            y: (y + 3.5).toFixed(1),
            'text-anchor': 'end',
            'font-size': 10,
            fill: '#a6a6ae'
          },
          fmtAxisTime(val)
        )
      );
    }

    // Vertical X ticks
    const xTickCount = Math.min(6, Math.max(2, lapMax - lapMin));
    for (let i = 0; i <= xTickCount; i++) {
      const lapVal = Math.round(lapMin + ((lapMax - lapMin) * i) / xTickCount);
      const x = xOf(lapVal);
      svg.appendChild(
        svgEl('line', {
          x1: x.toFixed(1),
          x2: x.toFixed(1),
          y1: padT,
          y2: H - padB,
          stroke: '#222226',
          'stroke-width': 1
        })
      );
      svg.appendChild(
        svgEl(
          'text',
          {
            x: x.toFixed(1),
            y: H - 8,
            'text-anchor': 'middle',
            'font-size': 10,
            fill: '#a6a6ae'
          },
          'V' + lapVal
        )
      );
    }

    // Selected lap marker
    if (ctx.selectedLap !== null && ctx.selectedLap >= lapMin && ctx.selectedLap <= lapMax) {
      const sx = xOf(ctx.selectedLap);
      svg.appendChild(
        svgEl('line', {
          x1: sx.toFixed(1),
          x2: sx.toFixed(1),
          y1: padT,
          y2: H - padB,
          stroke: '#ff5045',
          'stroke-width': 1.2,
          'stroke-dasharray': '3 3',
          opacity: 0.75
        })
      );
    }

    // Plot each stint
    for (const s of analysis.stints) {
      if (!s.clean.length) continue;
      const color = s.compound.bg;

      // Subtle connecting line for clean laps
      if (s.clean.length >= 2) {
        const ptsStr = s.clean.map(p => xOf(p.lap).toFixed(1) + ',' + yOf(p.time).toFixed(1)).join(' ');
        svg.appendChild(
          svgEl('polyline', {
            points: ptsStr,
            fill: 'none',
            stroke: color,
            'stroke-width': 1.3,
            opacity: 0.4
          })
        );
      }

      // Dashed linear regression trendline (stints with >= 4 clean laps)
      if (s.regression) {
        const firstLap = s.clean[0].lap;
        const lastLap = s.clean[s.clean.length - 1].lap;
        const y1 = Math.max(yMin, Math.min(yMax, s.regression.intercept + s.regression.slope * firstLap));
        const y2 = Math.max(yMin, Math.min(yMax, s.regression.intercept + s.regression.slope * lastLap));
        svg.appendChild(
          svgEl('line', {
            x1: xOf(firstLap).toFixed(1),
            y1: yOf(y1).toFixed(1),
            x2: xOf(lastLap).toFixed(1),
            y2: yOf(y2).toFixed(1),
            stroke: color,
            'stroke-width': 2.2,
            'stroke-dasharray': '6 4'
          })
        );
      }

      // Scatter points
      for (const p of s.clean) {
        const circle = svgEl('circle', {
          cx: xOf(p.lap).toFixed(1),
          cy: yOf(p.time).toFixed(1),
          r: ctx.selectedLap === p.lap ? 4.8 : 3.2,
          fill: color,
          stroke: ctx.selectedLap === p.lap ? '#ffffff' : '#101012',
          'stroke-width': ctx.selectedLap === p.lap ? 1.6 : 1
        });
        circle.appendChild(
          svgEl(
            'title',
            {},
            'Volta ' + p.lap + ' · ' + fmtLapTime(p.time) + ' · Stint ' + s.stint + ' (' + s.compound.label + ')'
          )
        );
        svg.appendChild(circle);
      }
    }

    panel.appendChild(el('div', { className: 'f1s-chart-box' }, [svg]));

    // Summary pills per stint
    const pills = el('div', { className: 'f1s-pills' });
    for (const s of analysis.stints) {
      let slopeText = 'Dados insuf. (<4v)';
      let slopeClass = 'f1s-pill-slope';
      if (s.regression) {
        slopeText = fmtSigned(s.regression.slope, 3) + ' s/volta';
        if (s.regression.slope > 0.02) slopeClass += ' f1s-loss';
        else if (s.regression.slope < -0.02) slopeClass += ' f1s-gain';
      }

      pills.appendChild(
        el('div', { className: 'f1s-pill' }, [
          el('span', {
            className: 'f1s-pill-comp',
            style: { backgroundColor: s.compound.bg, color: s.compound.fg },
            text: s.compound.short
          }),
          el('span', { text: 'S' + s.stint + ' (V' + s.lapStart + '–' + s.lapEnd + ')' }),
          el('span', { className: slopeClass, text: slopeText })
        ])
      );
    }

    panel.appendChild(pills);
    panel.appendChild(
      el('p', {
        className: 'f1s-note',
        text: 'Excluídas automaticamente: voltas de saída dos boxes, SC/VSC/bandeira amarela e outliers (> 107% da mediana do stint).'
      })
    );

    return panel;
  }

  /* ---------- Section 3: Pit Stops (Boxes) ---------- */

  function renderPitStopsPanel(ctx, containerEl) {
    const panel = el('section', { className: 'f1s-panel f1s-panel--full' });
    const uiState = getUiState(containerEl);

    const normalizedStops = ctx.pitStops
      .map(p => ({
        driver: toInt(p && p.driver),
        lap: toInt(p && p.lap),
        stopDuration: toNum(p && p.stopDuration),
        laneDuration: toNum(p && p.laneDuration),
        recordedAt: p && p.recordedAt ? String(p.recordedAt) : null
      }))
      .filter(p => p.driver !== null && p.lap !== null)
      .sort((a, b) => a.lap - b.lap || a.driver - b.driver);

    // Fastest stop in session
    let fastestStop = null;
    for (const p of normalizedStops) {
      if (p.stopDuration !== null && p.stopDuration > 0) {
        if (!fastestStop || p.stopDuration < fastestStop.stopDuration) {
          fastestStop = p;
        }
      }
    }

    // Selected driver stops
    const selectedStops =
      ctx.selectedDriver !== null ? normalizedStops.filter(p => p.driver === ctx.selectedDriver) : [];
    const selDriverInfo = ctx.selectedDriver !== null ? ctx.driverMap.get(ctx.selectedDriver) : null;

    // Filter toggle buttons
    const btnSelected = el('button', {
      type: 'button',
      className: 'f1s-toggle-btn',
      'aria-pressed': uiState.pitFilter === 'selected' ? 'true' : 'false',
      text: selDriverInfo ? 'Piloto (' + selDriverInfo.acronym + ')' : 'Piloto selecionado'
    });
    const btnAll = el('button', {
      type: 'button',
      className: 'f1s-toggle-btn',
      'aria-pressed': uiState.pitFilter === 'all' ? 'true' : 'false',
      text: 'Todos os pilotos'
    });

    const tableContainer = el('div', { className: 'f1s-table-host' });

    function paintTable() {
      tableContainer.replaceChildren();
      const filtered =
        uiState.pitFilter === 'selected' && ctx.selectedDriver !== null
          ? normalizedStops.filter(p => p.driver === ctx.selectedDriver)
          : normalizedStops;

      if (!filtered.length) {
        tableContainer.appendChild(
          el('div', {
            className: 'f1s-empty',
            text:
              uiState.pitFilter === 'selected'
                ? 'Nenhuma parada registrada para o piloto selecionado.'
                : 'Nenhuma parada nos boxes registrada nesta sessão.'
          })
        );
        return;
      }

      const tbody = el('tbody');
      for (const p of filtered) {
        const drv = ctx.driverMap.get(p.driver) || {
          number: p.driver,
          acronym: '#' + p.driver,
          teamColour: '#636366'
        };
        const isSel = ctx.selectedDriver !== null && p.driver === ctx.selectedDriver;
        const isFastest =
          fastestStop !== null &&
          p.stopDuration !== null &&
          Math.abs(p.stopDuration - fastestStop.stopDuration) < 0.0005 &&
          p.driver === fastestStop.driver &&
          p.lap === fastestStop.lap;

        const driverBtn = el(
          'button',
          {
            type: 'button',
            className: 'f1s-driver-link',
            onClick: () => {
              if (ctx.onSelectDriver) ctx.onSelectDriver(p.driver);
            }
          },
          [
            el('span', { className: 'f1s-team-bar', style: { backgroundColor: drv.teamColour } }),
            el('span', { className: 'f1s-acro', text: drv.acronym }),
            el('span', { className: 'f1s-num', text: '#' + p.driver })
          ]
        );

        tbody.appendChild(
          el('tr', { className: isSel ? 'f1s-row-selected' : '' }, [
            el('td', {}, [driverBtn]),
            el('td', { text: 'V' + p.lap }),
            el('td', {
              className: isFastest ? 'f1s-gain' : '',
              text: p.stopDuration !== null && p.stopDuration > 0 ? fmtSec(p.stopDuration, 2) : '—'
            }),
            el('td', {
              text: p.laneDuration !== null && p.laneDuration > 0 ? fmtSec(p.laneDuration, 2) : '—'
            })
          ])
        );
      }

      const table = el('table', { className: 'f1s-table' }, [
        el('thead', {}, [
          el('tr', {}, [
            el('th', { text: 'Piloto' }),
            el('th', { text: 'Volta' }),
            el('th', { text: 'Tempo parado' }),
            el('th', { text: 'Tempo no pit lane' })
          ])
        ]),
        tbody
      ]);

      tableContainer.appendChild(el('div', { className: 'f1s-table-scroll' }, [table]));
    }

    btnSelected.addEventListener('click', () => {
      uiState.pitFilter = 'selected';
      btnSelected.setAttribute('aria-pressed', 'true');
      btnAll.setAttribute('aria-pressed', 'false');
      paintTable();
    });

    btnAll.addEventListener('click', () => {
      uiState.pitFilter = 'all';
      btnAll.setAttribute('aria-pressed', 'true');
      btnSelected.setAttribute('aria-pressed', 'false');
      paintTable();
    });

    // Header
    panel.appendChild(
      el('div', { className: 'f1s-head' }, [
        el('div', { className: 'f1s-title-group' }, [
          el('h2', { className: 'f1s-title', text: 'Pit Stops (Boxes)' }),
          el('span', { className: 'f1s-meta', text: normalizedStops.length + ' paradas na sessão' })
        ]),
        el('div', { className: 'f1s-toggle-group', role: 'group', 'aria-label': 'Filtro de pit stops' }, [
          btnSelected,
          btnAll
        ])
      ])
    );

    // KPIs
    const fastestDrv = fastestStop ? ctx.driverMap.get(fastestStop.driver) : null;
    const fastestSub = fastestStop
      ? (fastestDrv ? fastestDrv.acronym : '#' + fastestStop.driver) + ' · V' + fastestStop.lap
      : 'Sem registro';

    const selectedLapsSub = selectedStops.length
      ? (selDriverInfo ? selDriverInfo.acronym + ' · ' : '') +
        selectedStops.map(s => 'V' + s.lap).join(', ')
      : selDriverInfo
      ? selDriverInfo.acronym + ' · Sem paradas'
      : 'Nenhum piloto selecionado';

    panel.appendChild(
      el('div', { className: 'f1s-kpis' }, [
        el('div', { className: 'f1s-kpi' }, [
          el('span', { className: 'f1s-kpi-label', text: 'Parada mais rápida' }),
          el('span', {
            className: 'f1s-kpi-val' + (fastestStop ? ' f1s-gain' : ''),
            text: fastestStop ? fmtSec(fastestStop.stopDuration, 2) : '—'
          }),
          el('span', { className: 'f1s-kpi-sub', text: fastestSub })
        ]),
        el('div', { className: 'f1s-kpi' }, [
          el('span', { className: 'f1s-kpi-label', text: 'Tempo médio no pit lane' }),
          el('span', {
            className: 'f1s-kpi-val',
            text: ctx.avgLaneDuration !== null ? fmtSec(ctx.avgLaneDuration, 2) : '—'
          }),
          el('span', {
            className: 'f1s-kpi-sub',
            text: ctx.avgLaneDuration !== null ? 'Média da sessão' : 'Sem dados de pit lane'
          })
        ]),
        el('div', { className: 'f1s-kpi' }, [
          el('span', { className: 'f1s-kpi-label', text: 'Paradas do piloto' }),
          el('span', {
            className: 'f1s-kpi-val',
            text: ctx.selectedDriver !== null ? String(selectedStops.length) : '—'
          }),
          el('span', { className: 'f1s-kpi-sub', text: selectedLapsSub })
        ])
      ])
    );

    paintTable();
    panel.appendChild(tableContainer);
    return panel;
  }

  /* ---------- Section 4: Pit Window & Projeção de Alcance (Catch-up) ---------- */

  function buildIntervalSnapshot(ctx) {
    if (!ctx.intervals.length) return [];

    const parsed = [];
    let minTs = Infinity;
    let maxTs = -Infinity;

    for (let i = 0; i < ctx.intervals.length; i++) {
      const iv = ctx.intervals[i];
      const drv = toInt(iv && iv.driver);
      if (drv === null) continue;
      const ts = parseTimestamp(iv.recordedAt);
      if (ts !== null) {
        if (ts < minTs) minTs = ts;
        if (ts > maxTs) maxTs = ts;
      }
      parsed.push({
        driver: drv,
        ts,
        idx: i,
        intervalS: toNum(iv.intervalS),
        intervalRaw: iv.intervalRaw != null ? String(iv.intervalRaw) : null,
        gapS: toNum(iv.gapS),
        gapRaw: iv.gapRaw != null ? String(iv.gapRaw) : null
      });
    }

    if (!parsed.length) return [];

    // Estimate target timestamp near selectedLap if intervals span a time range
    let targetTs = null;
    if (
      Number.isFinite(minTs) &&
      Number.isFinite(maxTs) &&
      maxTs > minTs &&
      ctx.selectedLap !== null &&
      ctx.maxLap > 1
    ) {
      const frac = Math.max(0, Math.min(1, ctx.selectedLap / ctx.maxLap));
      targetTs = minTs + (maxTs - minTs) * frac;
    }

    // Group by driver and pick latest entry <= targetTs (or latest overall)
    const byDriver = new Map();
    for (const item of parsed) {
      if (!byDriver.has(item.driver)) byDriver.set(item.driver, []);
      byDriver.get(item.driver).push(item);
    }

    const snapshot = [];
    for (const [drv, list] of byDriver.entries()) {
      list.sort((a, b) => {
        if (a.ts !== null && b.ts !== null && a.ts !== b.ts) return a.ts - b.ts;
        return a.idx - b.idx;
      });

      let chosen = list[list.length - 1];
      if (targetTs !== null) {
        let bestBefore = null;
        for (const item of list) {
          if (item.ts !== null && item.ts <= targetTs) {
            bestBefore = item;
          }
        }
        chosen = bestBefore || list[0];
      }

      // Normalize leader gapS = 0 if gapRaw says LEADER or result says P1
      let gapS = chosen.gapS;
      const gapRawUpper = (chosen.gapRaw || '').trim().toUpperCase();
      const res = ctx.resultMap.get(drv);
      const isLapped = /LAP/i.test(gapRawUpper);

      if (gapS === null && !isLapped) {
        if (gapRawUpper === 'LEADER' || gapRawUpper === '0' || gapRawUpper === '0.0' || (res && res.position === 1)) {
          gapS = 0;
        }
      }

      snapshot.push({
        driver: drv,
        gapS,
        gapRaw: chosen.gapRaw,
        intervalS: chosen.intervalS,
        intervalRaw: chosen.intervalRaw,
        isLapped
      });
    }

    // Sort by numeric gapS ascending; lapped/unknown cars follow ordered by results position
    snapshot.sort((a, b) => {
      const aHas = a.gapS !== null && !a.isLapped;
      const bHas = b.gapS !== null && !b.isLapped;
      if (aHas && bHas) return a.gapS - b.gapS;
      if (aHas) return -1;
      if (bHas) return 1;
      const pa = (ctx.resultMap.get(a.driver) && ctx.resultMap.get(a.driver).position) || 999;
      const pb = (ctx.resultMap.get(b.driver) && ctx.resultMap.get(b.driver).position) || 999;
      return pa - pb || a.driver - b.driver;
    });

    return snapshot;
  }

  function getLastCleanPace(ctx, driverNumber, upToLap, count) {
    const nCount = count || 5;
    const rawLaps = ctx.laps
      .filter(l => {
        const d = toInt(l && l.driver);
        const ln = toInt(l && l.lap);
        const t = toNum(l && l.time);
        if (d !== driverNumber || ln === null || t === null || t <= 0) return false;
        if (upToLap !== null && ln > upToLap) return false;
        if (l.pitOut) return false;
        if (ctx.neutralizedLaps.has(ln)) return false;
        return true;
      })
      .map(l => ({ lap: toInt(l.lap), time: toNum(l.time) }))
      .sort((a, b) => a.lap - b.lap);

    if (!rawLaps.length) return null;

    const med = median(rawLaps.map(r => r.time));
    const clean = rawLaps.filter(r => med === null || r.time <= med * 1.07);
    if (clean.length < 2) return null;

    const recent = clean.slice(-nCount);
    const avg = recent.reduce((acc, r) => acc + r.time, 0) / recent.length;
    return { avg, lapsUsed: recent.length };
  }

  function renderEstimatesPanel(ctx) {
    const panel = el('section', { className: 'f1s-panel' });

    panel.appendChild(
      el('div', { className: 'f1s-head' }, [
        el('div', { className: 'f1s-title-group' }, [
          el('h2', { className: 'f1s-title', text: 'Pit Window & Projeção de Alcance' }),
          el('span', { className: 'f1s-badge-est', text: 'ESTIMATIVA' })
        ])
      ])
    );

    if (!isRaceSession(ctx.session)) {
      panel.appendChild(
        el('div', { className: 'f1s-empty', text: 'Disponível apenas em sessões de corrida.' })
      );
      return panel;
    }

    if (!ctx.intervals.length) {
      panel.appendChild(
        el('div', {
          className: 'f1s-empty',
          text: 'Dados de intervalos indisponíveis para estimativa de Pit Window e Alcance.'
        })
      );
      return panel;
    }

    if (ctx.selectedDriver === null) {
      panel.appendChild(
        el('div', {
          className: 'f1s-empty',
          text: 'Selecione um piloto para calcular Pit Window e projeção de alcance.'
        })
      );
      return panel;
    }

    const snapshot = buildIntervalSnapshot(ctx);
    const stack = el('div', { className: 'f1s-est-stack' });
    stack.appendChild(renderPitWindowCard(ctx, snapshot));
    stack.appendChild(renderCatchupCard(ctx, snapshot));
    panel.appendChild(stack);
    return panel;
  }

  function renderPitWindowCard(ctx, snapshot) {
    const pitLoss = ctx.avgLaneDuration !== null && ctx.avgLaneDuration > 0 ? ctx.avgLaneDuration : DEFAULT_PIT_LOSS_S;
    const isFallbackLoss = ctx.avgLaneDuration === null || ctx.avgLaneDuration <= 0;

    const card = el('div', { className: 'f1s-subcard' }, [
      el('div', { className: 'f1s-subcard-head' }, [
        el('h3', { className: 'f1s-subcard-title', text: 'Pit Window (Retorno projetado)' }),
        el('span', {
          className: 'f1s-meta',
          text: 'Perda: +' + fmtSec(pitLoss, 1) + (isFallbackLoss ? ' (padrão)' : '')
        })
      ])
    ]);

    const selIdx = snapshot.findIndex(s => s.driver === ctx.selectedDriver);
    const selEntry = selIdx >= 0 ? snapshot[selIdx] : null;

    if (!selEntry || selEntry.gapS === null || selEntry.isLapped) {
      card.appendChild(
        el('div', {
          className: 'f1s-empty',
          text: 'Gap numérico indisponível para o piloto selecionado neste instante.'
        })
      );
      return card;
    }

    const currentPos = selIdx + 1;
    const rejoinGap = selEntry.gapS + pitLoss;

    const others = snapshot.filter(s => s.driver !== ctx.selectedDriver);
    let carAhead = null;
    let carBehind = null;
    let countAhead = 0;

    for (const o of others) {
      if (o.gapS !== null && !o.isLapped && o.gapS < rejoinGap) {
        countAhead++;
        carAhead = o;
      } else if (!carBehind) {
        carBehind = o;
      }
    }

    const rejoinPos = countAhead + 1;
    const posDelta = rejoinPos - currentPos;
    const drvInfo = ctx.driverMap.get(ctx.selectedDriver);

    const deltaLabel =
      posDelta === 0
        ? 'Mantém posição'
        : posDelta > 0
        ? '-' + posDelta + (posDelta === 1 ? ' pos.' : ' pos.')
        : '+' + Math.abs(posDelta) + ' pos.';

    card.appendChild(
      el('div', { className: 'f1s-rejoin-hero' }, [
        el('span', {
          className: 'f1s-rejoin-pos',
          text: 'P' + currentPos + ' → P' + rejoinPos
        }),
        el('span', {
          className: 'f1s-meta' + (posDelta > 0 ? ' f1s-loss' : ' f1s-gain'),
          text: (drvInfo ? drvInfo.acronym + ' · ' : '') + deltaLabel
        })
      ])
    );

    const aheadText = carAhead
      ? (ctx.driverMap.get(carAhead.driver)?.acronym || '#' + carAhead.driver) +
        ' (+' +
        fmtSec(rejoinGap - carAhead.gapS, 1) +
        ')'
      : 'Liderança livre';

    let behindText = 'Último do pelotão';
    if (carBehind) {
      const bAcro = ctx.driverMap.get(carBehind.driver)?.acronym || '#' + carBehind.driver;
      if (carBehind.gapS !== null && !carBehind.isLapped) {
        behindText = bAcro + ' (+' + fmtSec(carBehind.gapS - rejoinGap, 1) + ')';
      } else {
        behindText = bAcro + (carBehind.gapRaw ? ' (' + carBehind.gapRaw + ')' : ' (retardatário)');
      }
    }

    card.appendChild(
      el('div', { className: 'f1s-rejoin-neighbors' }, [
        el('div', { className: 'f1s-neighbor' }, [
          el('span', { className: 'f1s-neighbor-lbl', text: 'Atrás de' }),
          el('span', { className: 'f1s-neighbor-val', text: aheadText })
        ]),
        el('div', { className: 'f1s-neighbor' }, [
          el('span', { className: 'f1s-neighbor-lbl', text: 'À frente de' }),
          el('span', { className: 'f1s-neighbor-val', text: behindText })
        ])
      ])
    );

    return card;
  }

  function renderCatchupCard(ctx, snapshot) {
    const card = el('div', { className: 'f1s-subcard' }, [
      el('div', { className: 'f1s-subcard-head' }, [
        el('h3', { className: 'f1s-subcard-title', text: 'Projeção de Alcance (Catch-up)' }),
        el('span', { className: 'f1s-meta', text: 'Ritmo limpo (últ. 5v)' })
      ])
    ]);

    const selIdx = snapshot.findIndex(s => s.driver === ctx.selectedDriver);
    let aheadDriverNum = null;
    let intervalS = null;

    if (selIdx === 0) {
      card.appendChild(
        el('div', {
          className: 'f1s-catch-status f1s-catch-status--lead',
          text: 'Piloto na liderança — nenhum carro à frente.'
        })
      );
      return card;
    } else if (selIdx > 0) {
      const selEntry = snapshot[selIdx];
      const aheadEntry = snapshot[selIdx - 1];
      aheadDriverNum = aheadEntry.driver;
      intervalS = selEntry.intervalS;
      if (
        intervalS === null &&
        selEntry.gapS !== null &&
        aheadEntry.gapS !== null &&
        !selEntry.isLapped &&
        !aheadEntry.isLapped
      ) {
        intervalS = Math.max(0, selEntry.gapS - aheadEntry.gapS);
      }
    } else {
      // Fallback to results ordering
      const selRes = ctx.resultMap.get(ctx.selectedDriver);
      if (selRes && selRes.position === 1) {
        card.appendChild(
          el('div', {
            className: 'f1s-catch-status f1s-catch-status--lead',
            text: 'Piloto na liderança — nenhum carro à frente.'
          })
        );
        return card;
      }
      if (selRes && selRes.position !== null && selRes.position > 1) {
        for (const r of ctx.resultMap.values()) {
          if (r.position === selRes.position - 1) {
            aheadDriverNum = r.driver;
            break;
          }
        }
      }
    }

    if (aheadDriverNum === null || intervalS === null) {
      card.appendChild(
        el('div', {
          className: 'f1s-empty',
          text: 'Intervalo para o carro à frente indisponível neste instante.'
        })
      );
      return card;
    }

    const aheadInfo = ctx.driverMap.get(aheadDriverNum);
    const aheadAcro = aheadInfo ? aheadInfo.acronym : '#' + aheadDriverNum;

    const drvPace = getLastCleanPace(ctx, ctx.selectedDriver, ctx.selectedLap, 5);
    const aheadPace = getLastCleanPace(ctx, aheadDriverNum, ctx.selectedLap, 5);

    if (!drvPace || !aheadPace) {
      card.appendChild(
        el('div', {
          className: 'f1s-empty',
          text: 'Voltas limpas insuficientes para comparar ritmo com ' + aheadAcro + '.'
        })
      );
      return card;
    }

    // Positive gainPerLap means selectedDriver is faster than car ahead
    const gainPerLap = aheadPace.avg - drvPace.avg;
    const paceDiffDisplay = fmtSigned(-gainPerLap, 3) + ' s/v';

    card.appendChild(
      el('div', { className: 'f1s-meta' }, [
        'Alvo: ' +
          aheadAcro +
          ' · Intervalo: ' +
          fmtSec(intervalS, 2) +
          ' · Delta ritmo: ' +
          paceDiffDisplay
      ])
    );

    if (gainPerLap <= 0.005) {
      card.appendChild(
        el('div', {
          className: 'f1s-catch-status f1s-catch-status--slow',
          text: 'Ritmo mais lento que o carro à frente (' + paceDiffDisplay + ').'
        })
      );
      return card;
    }

    const lapsToDrs = intervalS <= 1.0 ? 0 : Math.ceil((intervalS - 1.0) / gainPerLap);
    const lapsToOvertake = Math.max(1, Math.ceil(intervalS / gainPerLap));

    const drsText =
      lapsToDrs === 0
        ? 'Já na zona de DRS'
        : '~' + lapsToDrs + (lapsToDrs === 1 ? ' volta' : ' voltas');

    let overtakeText = '~' + lapsToOvertake + (lapsToOvertake === 1 ? ' volta' : ' voltas');
    if (ctx.selectedLap !== null && ctx.maxLap > 1) {
      const targetLap = ctx.selectedLap + lapsToOvertake;
      overtakeText += targetLap <= ctx.maxLap ? ' (V' + targetLap + ')' : ' (após fim)';
    }

    card.appendChild(
      el('div', { className: 'f1s-catch-metrics' }, [
        el('div', { className: 'f1s-neighbor' }, [
          el('span', { className: 'f1s-neighbor-lbl', text: 'Zona de DRS (< 1,0 s)' }),
          el('span', { className: 'f1s-neighbor-val f1s-gain', text: drsText })
        ]),
        el('div', { className: 'f1s-neighbor' }, [
          el('span', { className: 'f1s-neighbor-lbl', text: 'Ultrapassagem (0,0 s)' }),
          el('span', { className: 'f1s-neighbor-val f1s-gain', text: overtakeText })
        ])
      ])
    );

    return card;
  }

  /* ---------- Public Entrypoint ---------- */

  function render(containerEl, state) {
    if (!containerEl || !(containerEl instanceof Element)) return;

    const ctx = buildContext(state);

    const root = el('div', { className: 'f1s-root' }, [
      el('div', { className: 'f1s-grid' }, [
        renderStintGantt(ctx),
        renderDegradationPanel(ctx),
        renderEstimatesPanel(ctx),
        renderPitStopsPanel(ctx, containerEl)
      ])
    ]);

    containerEl.replaceChildren(root);
  }

  window.F1Modules = window.F1Modules || {};
  window.F1Modules.strategy = { render };
})();
