(function (global) {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const RPM_MIN = 0;
  const RPM_MAX = 13500;
  const RPM_REDLINE = 11800;
  const GAP_THRESHOLD = 0.036;

  const SEGMENT_MAP = {
    2051: { cls: 'f1-seg--purple', color: '#c084fc', label: 'Melhor geral' },
    2049: { cls: 'f1-seg--green', color: '#5ee6a0', label: 'Melhor pessoal' },
    2048: { cls: 'f1-seg--yellow', color: '#facc15', label: 'Mais lento' },
    2064: { cls: 'f1-seg--pit', color: '#94a3b8', label: 'Pitlane' }
  };
  const SEGMENT_DEFAULT = { cls: 'f1-seg--none', color: '#2d2d32', label: 'Sem dado' };

  const COMPOUND_INFO = {
    SOFT: { label: 'Macio', cls: 'f1-tyre-dot--soft' },
    MEDIUM: { label: 'Médio', cls: 'f1-tyre-dot--medium' },
    HARD: { label: 'Duro', cls: 'f1-tyre-dot--hard' },
    INTERMEDIATE: { label: 'Inter', cls: 'f1-tyre-dot--intermediate' },
    WET: { label: 'Chuva', cls: 'f1-tyre-dot--wet' }
  };

  /* ------------------------------------------------------------------------
     Formatting & DOM helpers (XSS-safe)
     ------------------------------------------------------------------------ */

  function isFiniteNum(v) {
    return v != null && v !== '' && typeof v !== 'boolean' && Number.isFinite(Number(v));
  }

  function formatIntPt(n) {
    const rounded = Math.round(Number(n));
    const sign = rounded < 0 ? '-' : '';
    const digits = String(Math.abs(rounded)).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return sign + digits;
  }

  function formatDecPt(n, decimals) {
    const d = decimals == null ? 1 : decimals;
    const fixed = Number(n).toFixed(d);
    const parts = fixed.split('.');
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return parts.length > 1 ? parts[0] + ',' + parts[1] : parts[0];
  }

  function formatLapTime(seconds) {
    if (!isFiniteNum(seconds) || Number(seconds) < 0) return '—';
    const ms = Math.round(Number(seconds) * 1000);
    const mins = Math.floor(ms / 60000);
    const secs = Math.floor((ms % 60000) / 1000);
    const rem = ms % 1000;
    return mins + ':' + String(secs).padStart(2, '0') + ',' + String(rem).padStart(3, '0');
  }

  function formatSigned(val, decimals, suffix) {
    if (!isFiniteNum(val)) return '';
    const n = Number(val);
    const threshold = decimals > 0 ? Math.pow(10, -decimals) / 2 : 0.5;
    if (Math.abs(n) < threshold) {
      return '0' + (suffix || '');
    }
    const prefix = n > 0 ? '+' : '';
    const body = decimals > 0 ? formatDecPt(n, decimals) : formatIntPt(n);
    return prefix + body + (suffix || '');
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function svgElNode(parent, tag, attrs, text) {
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

  /* ------------------------------------------------------------------------
     4. formatRPM(val)
     ------------------------------------------------------------------------ */

  function formatRPM(val) {
    if (!isFiniteNum(val) || Number(val) < 0) {
      return {
        text: '—',
        pct: 0,
        value: null,
        isRedline: false,
        toString() {
          return this.text;
        }
      };
    }
    const rounded = Math.round(Number(val));
    const clampedPct = Math.max(0, Math.min(100, (rounded / RPM_MAX) * 100));
    const text = formatIntPt(rounded);
    return {
      text,
      pct: Math.round(clampedPct * 100) / 100,
      value: rounded,
      isRedline: rounded >= RPM_REDLINE,
      toString() {
        return this.text;
      }
    };
  }

  /* ------------------------------------------------------------------------
     1. renderRPMChart(svgEl, trace, base, isTwoDriverMode, onSeek)
     ------------------------------------------------------------------------ */

  function buildRpmPath(samples, xFn, yFn) {
    if (!Array.isArray(samples) || samples.length === 0) return '';
    let d = '';
    let prevF = -1;
    for (let i = 0; i < samples.length; i++) {
      const sample = samples[i];
      if (!Array.isArray(sample) || sample.length < 7) {
        prevF = -1;
        continue;
      }
      const f = sample[1];
      const rpm = sample[6];
      if (!isFiniteNum(f) || !isFiniteNum(rpm)) {
        prevF = -1;
        continue;
      }
      const frac = Math.max(0, Math.min(1, Number(f)));
      const clampedRpm = Math.max(RPM_MIN, Math.min(RPM_MAX, Number(rpm)));
      const cmd = prevF < 0 || frac < prevF || frac - prevF > GAP_THRESHOLD ? 'M' : 'L';
      d += cmd + xFn(frac).toFixed(2) + ' ' + yFn(clampedRpm).toFixed(2);
      prevF = frac;
    }
    return d;
  }

  function renderRPMChart(svgEl, trace, base, isTwoDriverMode, onSeek) {
    const noop = function () {};
    if (!svgEl) return noop;

    svgEl.replaceChildren();
    svgEl.classList.add('f1-rpm-svg');

    const w = Math.max(220, Math.round(svgEl.clientWidth || 420));
    const h = Math.max(84, Math.round(svgEl.clientHeight || 120));
    const left = 40;
    const right = w - 12;
    const top = 10;
    const bottom = h - 22;
    const plotW = Math.max(1, right - left);
    const plotH = Math.max(1, bottom - top);

    svgEl.setAttribute('viewBox', '0 0 ' + w + ' ' + h);

    const x = function (f) {
      return left + f * plotW;
    };
    const y = function (v) {
      return bottom - ((v - RPM_MIN) / (RPM_MAX - RPM_MIN)) * plotH;
    };

    // Horizontal gridlines & Y-axis labels
    const yTicks = [
      { val: 0, label: '0', cls: 'f1-rpm-grid f1-rpm-grid--base' },
      { val: 4500, label: '4,5k', cls: 'f1-rpm-grid' },
      { val: 9000, label: '9k', cls: 'f1-rpm-grid' },
      { val: 13500, label: '13,5k', cls: 'f1-rpm-grid' }
    ];

    for (const tick of yTicks) {
      const yy = y(tick.val);
      svgElNode(svgEl, 'line', {
        x1: left,
        x2: right,
        y1: yy.toFixed(2),
        y2: yy.toFixed(2),
        class: tick.cls
      });
      svgElNode(
        svgEl,
        'text',
        {
          x: left - 6,
          y: (yy + 3.5).toFixed(2),
          'text-anchor': 'end',
          class: 'f1-rpm-axis-text'
        },
        tick.label
      );
    }

    // Subtle shift/redline guide at 12,000 RPM
    const redlineY = y(12000);
    svgElNode(svgEl, 'line', {
      x1: left,
      x2: right,
      y1: redlineY.toFixed(2),
      y2: redlineY.toFixed(2),
      class: 'f1-rpm-grid--redline'
    });

    // X-axis track percentage ticks
    const xTicks = [0, 0.25, 0.5, 0.75, 1];
    for (const f of xTicks) {
      const anchor = f === 0 ? 'start' : f === 1 ? 'end' : 'middle';
      svgElNode(
        svgEl,
        'text',
        {
          x: x(f).toFixed(2),
          y: h - 5,
          'text-anchor': anchor,
          class: 'f1-rpm-axis-text'
        },
        Math.round(f * 100) + '%'
      );
    }

    const basePath = buildRpmPath(base, x, y);
    const tracePath = buildRpmPath(trace, x, y);

    if (!basePath && !tracePath) {
      svgElNode(
        svgEl,
        'text',
        {
          x: (left + right) / 2,
          y: (top + bottom) / 2 + 4,
          class: 'f1-rpm-empty'
        },
        'Sem dados de RPM'
      );
      svgEl.onpointerdown = null;
      return noop;
    }

    if (basePath) {
      svgElNode(svgEl, 'path', {
        d: basePath,
        class: isTwoDriverMode
          ? 'f1-rpm-path-ref f1-rpm-path-ref--two-driver'
          : 'f1-rpm-path-ref',
        stroke: isTwoDriverMode ? '#38bdf8' : '#b0adb4',
        'stroke-dasharray': isTwoDriverMode ? 'none' : '4 4'
      });
    }

    if (tracePath) {
      svgElNode(svgEl, 'path', {
        d: tracePath,
        class: 'f1-rpm-path-primary',
        stroke: '#ff5045'
      });
    }

    const guide = svgElNode(svgEl, 'line', {
      x1: left.toFixed(2),
      x2: left.toFixed(2),
      y1: top,
      y2: bottom,
      class: 'f1-rpm-cursor'
    });

    function moveCursor(fraction) {
      if (!isFiniteNum(fraction)) return;
      const clamped = Math.max(0, Math.min(1, Number(fraction)));
      const px = x(clamped).toFixed(2);
      guide.setAttribute('x1', px);
      guide.setAttribute('x2', px);
    }

    svgEl.onpointerdown = function (event) {
      if (typeof onSeek !== 'function') return;
      const rect = svgEl.getBoundingClientRect();
      if (!rect.width) return;
      const vx = ((event.clientX - rect.left) / rect.width) * w;
      const frac = Math.max(0, Math.min(1, (vx - left) / plotW));
      onSeek(frac);
    };

    return moveCursor;
  }

  /* ------------------------------------------------------------------------
     2. renderLapInsightStrip(containerEl, opts)
     ------------------------------------------------------------------------ */

  function createStatCell(label, valText, deltaText, deltaToneClass) {
    const cell = el('div', 'f1-stat-cell');
    cell.appendChild(el('span', 'f1-stat-label', label));
    cell.appendChild(el('strong', 'f1-stat-val', valText));
    if (deltaText) {
      cell.appendChild(el('span', 'f1-stat-delta' + (deltaToneClass ? ' ' + deltaToneClass : ''), deltaText));
    }
    return cell;
  }

  function speedTone(delta) {
    if (!isFiniteNum(delta) || Math.abs(Number(delta)) < 0.05) return '';
    return Number(delta) > 0 ? 'f1-gain' : 'f1-loss';
  }

  function timeTone(delta) {
    if (!isFiniteNum(delta) || Math.abs(Number(delta)) < 0.0005) return '';
    return Number(delta) < 0 ? 'f1-gain' : 'f1-loss';
  }

  function renderLapInsightStrip(containerEl, opts) {
    if (!containerEl) return;
    const { driverA, lapA, driverB, lapB, isTwoDriverMode } = opts || {};

    containerEl.replaceChildren();

    const strip = el('div', 'f1-insight-strip');

    /* --- Group 1: Velocidades --- */
    const speedsGroup = el('section', 'f1-insight-group f1-insight-group--speeds');
    const speedsHead = el('div', 'f1-insight-head');
    speedsHead.appendChild(el('h3', 'f1-insight-title', 'Velocidades'));
    speedsHead.appendChild(el('span', 'f1-insight-unit', 'km/h'));
    speedsGroup.appendChild(speedsHead);

    const speedGrid = el('div', 'f1-speed-grid');
    const speedMetrics = [
      { label: 'I1', a: lapA?.i1, b: lapB?.i1, dec: 0 },
      { label: 'I2', a: lapA?.i2, b: lapB?.i2, dec: 0 },
      { label: 'Speed Trap', a: lapA?.st, b: lapB?.st, dec: 0 },
      { label: 'Vel. Máx', a: lapA?.speedMax, b: lapB?.speedMax, dec: 0 },
      { label: 'Vel. Média', a: lapA?.speedAvg, b: lapB?.speedAvg, dec: 1 }
    ];

    for (const m of speedMetrics) {
      const hasA = isFiniteNum(m.a);
      const hasB = isFiniteNum(m.b);
      const valText = hasA
        ? m.dec > 0
          ? formatDecPt(m.a, m.dec)
          : formatIntPt(m.a)
        : '—';
      let deltaText = '';
      let toneCls = '';
      if (hasA && hasB) {
        const diff = Number(m.a) - Number(m.b);
        deltaText = formatSigned(diff, m.dec, '');
        toneCls = speedTone(diff);
      }
      speedGrid.appendChild(createStatCell(m.label, valText, deltaText, toneCls));
    }
    speedsGroup.appendChild(speedGrid);
    strip.appendChild(speedsGroup);

    /* --- Group 2: Volta Ideal Teórica --- */
    const idealGroup = el('section', 'f1-insight-group f1-insight-group--ideal');
    const idealHead = el('div', 'f1-insight-head');
    idealHead.appendChild(el('h3', 'f1-insight-title', 'Volta Ideal'));

    if (
      isTwoDriverMode &&
      isFiniteNum(driverA?.theoreticalBest) &&
      isFiniteNum(driverB?.theoreticalBest)
    ) {
      const diffIdeal = Number(driverA.theoreticalBest) - Number(driverB.theoreticalBest);
      const refAcronym = driverB?.acronym ? String(driverB.acronym) : 'Ref';
      const vsText = 'vs ' + refAcronym + ' ' + formatSigned(diffIdeal, 3, ' s');
      idealHead.appendChild(
        el('span', 'f1-insight-unit ' + timeTone(diffIdeal), vsText)
      );
    } else if (driverA?.acronym) {
      idealHead.appendChild(el('span', 'f1-insight-unit', String(driverA.acronym)));
    }
    idealGroup.appendChild(idealHead);

    const idealMain = el('div', 'f1-ideal-main');
    const tb = driverA?.theoreticalBest;
    const lapTime = lapA?.time;
    idealMain.appendChild(el('strong', 'f1-ideal-time', formatLapTime(tb)));

    if (isFiniteNum(tb) && isFiniteNum(lapTime)) {
      const potential = Number(lapTime) - Number(tb);
      if (potential > 0.0005) {
        const potText =
          potential < 1
            ? 'Potencial: -' + Math.round(potential * 1000) + ' ms'
            : 'Potencial: -' + formatDecPt(potential, 3) + ' s';
        idealMain.appendChild(el('span', 'f1-ideal-potential f1-gain', potText));
      } else {
        idealMain.appendChild(el('span', 'f1-ideal-potential f1-gain', 'Volta ótima (0 ms)'));
      }
    } else {
      idealMain.appendChild(el('span', 'f1-ideal-potential', '—'));
    }
    idealGroup.appendChild(idealMain);

    const sectorsRow = el('div', 'f1-ideal-sectors');
    const bestSectors = Array.isArray(driverA?.bestSectors) ? driverA.bestSectors : [];
    const lapSectors = Array.isArray(lapA?.sectors) ? lapA.sectors : [];
    for (let i = 0; i < 3; i++) {
      const secBox = el('div', 'f1-ideal-sec');
      secBox.appendChild(el('span', 'f1-ideal-sec-label', 'Melhor S' + (i + 1)));
      const bestVal = bestSectors[i];
      const curVal = lapSectors[i];
      const isPb =
        isFiniteNum(bestVal) &&
        isFiniteNum(curVal) &&
        Math.abs(Number(curVal) - Number(bestVal)) < 0.001;
      secBox.appendChild(
        el(
          'span',
          'f1-ideal-sec-val' + (isPb ? ' f1-ideal-sec-val--pb' : ''),
          isFiniteNum(bestVal) ? formatDecPt(bestVal, 3) + ' s' : '—'
        )
      );
      sectorsRow.appendChild(secBox);
    }
    idealGroup.appendChild(sectorsRow);
    strip.appendChild(idealGroup);

    /* --- Group 3: Condução --- */
    const drivingGroup = el('section', 'f1-insight-group f1-insight-group--driving');
    const drivingHead = el('div', 'f1-insight-head');
    drivingHead.appendChild(el('h3', 'f1-insight-title', 'Condução'));
    if (lapA?.pitOut === true) {
      drivingHead.appendChild(el('span', 'f1-badge f1-badge--pitout', 'SAÍDA BOX'));
    } else if (isTwoDriverMode) {
      drivingHead.appendChild(el('span', 'f1-badge f1-badge--two-driver', '2 PILOTOS'));
    }
    drivingGroup.appendChild(drivingHead);

    const drivingGrid = el('div', 'f1-driving-grid');

    // % acelerador cheio
    const hasThrottleA = isFiniteNum(lapA?.throttlePct);
    const hasThrottleB = isFiniteNum(lapB?.throttlePct);
    const throttleVal = hasThrottleA ? formatDecPt(lapA.throttlePct, 1) + '%' : '—';
    let throttleDelta = '';
    let throttleTone = '';
    if (hasThrottleA && hasThrottleB) {
      const d = Number(lapA.throttlePct) - Number(lapB.throttlePct);
      throttleDelta = formatSigned(d, 1, ' pp');
      throttleTone = Math.abs(d) < 0.05 ? '' : d > 0 ? 'f1-gain' : 'f1-loss';
    }
    drivingGrid.appendChild(createStatCell('Acel. cheio', throttleVal, throttleDelta, throttleTone));

    // Frenagens
    const hasBrakeA = isFiniteNum(lapA?.brakingEvents);
    const hasBrakeB = isFiniteNum(lapB?.brakingEvents);
    const brakeVal = hasBrakeA ? formatIntPt(lapA.brakingEvents) : '—';
    let brakeDelta = '';
    if (hasBrakeA && hasBrakeB) {
      const d = Number(lapA.brakingEvents) - Number(lapB.brakingEvents);
      brakeDelta = formatSigned(d, 0, '');
    }
    drivingGrid.appendChild(createStatCell('Frenagens', brakeVal, brakeDelta, ''));

    // Idade do pneu + composto
    const tyreCell = el('div', 'f1-stat-cell');
    tyreCell.appendChild(el('span', 'f1-stat-label', 'Pneu'));
    const tyreValRow = el('div', 'f1-tyre-row');
    const compoundKey =
      typeof lapA?.compound === 'string' ? lapA.compound.toUpperCase() : '';
    const compoundMeta = COMPOUND_INFO[compoundKey];
    if (compoundMeta) {
      tyreValRow.appendChild(el('span', 'f1-tyre-dot ' + compoundMeta.cls));
    }
    const tyreAgeText = isFiniteNum(lapA?.tyreAge)
      ? formatIntPt(lapA.tyreAge) + ' v'
      : '—';
    tyreValRow.appendChild(el('strong', 'f1-stat-val', tyreAgeText));
    tyreCell.appendChild(tyreValRow);
    if (compoundMeta) {
      tyreCell.appendChild(el('span', 'f1-stat-delta', compoundMeta.label));
    }
    drivingGrid.appendChild(tyreCell);

    drivingGroup.appendChild(drivingGrid);
    strip.appendChild(drivingGroup);

    containerEl.appendChild(strip);
  }

  /* ------------------------------------------------------------------------
     3. renderMiniSectors(containerEl, lapA, lapB)
     ------------------------------------------------------------------------ */

  function hasSegments(lap) {
    if (!lap || !Array.isArray(lap.segments)) return false;
    return lap.segments.some(function (sec) {
      return Array.isArray(sec) && sec.length > 0;
    });
  }

  function resolveSegment(code) {
    return SEGMENT_MAP[code] || SEGMENT_DEFAULT;
  }

  function buildSegmentBar(segments, sectorIdx, isRef) {
    const bar = el('div', isRef ? 'f1-minisec-bar f1-minisec-bar--ref' : 'f1-minisec-bar');
    const list = Array.isArray(segments) && segments.length > 0 ? segments : [0];
    for (let i = 0; i < list.length; i++) {
      const code = list[i];
      const meta = resolveSegment(code);
      const seg = el('span', 'f1-minisec-seg ' + meta.cls);
      seg.title =
        (isRef ? 'Ref · ' : '') +
        'S' +
        (sectorIdx + 1) +
        ' · M' +
        (i + 1) +
        ' — ' +
        meta.label;
      bar.appendChild(seg);
    }
    return bar;
  }

  function renderMiniSectors(containerEl, lapA, lapB) {
    if (!containerEl) return;
    containerEl.replaceChildren();

    const wrap = el('div', 'f1-minisec');

    if (!hasSegments(lapA)) {
      wrap.appendChild(
        el('div', 'f1-minisec-empty', 'Mini-setores indisponíveis para esta volta.')
      );
      containerEl.appendChild(wrap);
      return;
    }

    const showRef = hasSegments(lapB);
    const sectorsRow = el('div', 'f1-minisec-sectors');

    for (let s = 0; s < 3; s++) {
      const segsA = Array.isArray(lapA.segments[s]) ? lapA.segments[s] : [];
      const segsB = showRef && Array.isArray(lapB.segments[s]) ? lapB.segments[s] : null;
      const weight = Math.max(1, segsA.length);

      const secCol = el('div', 'f1-minisec-sector');
      secCol.style.flex = weight + ' 1 0';

      const head = el('div', 'f1-minisec-sector-head');
      head.appendChild(el('span', '', 'S' + (s + 1)));
      if (segsA.length > 0) {
        head.appendChild(el('span', '', segsA.length + ' seg'));
      }
      secCol.appendChild(head);

      secCol.appendChild(buildSegmentBar(segsA, s, false));
      if (showRef) {
        secCol.appendChild(buildSegmentBar(segsB || [], s, true));
      }

      sectorsRow.appendChild(secCol);
    }

    wrap.appendChild(sectorsRow);

    // Compact legend
    const foot = el('div', 'f1-minisec-foot');
    const legend = el('div', 'f1-minisec-legend');
    const legendItems = [
      { cls: 'f1-seg--purple', text: 'Roxo · Melhor geral' },
      { cls: 'f1-seg--green', text: 'Verde · Melhor pessoal' },
      { cls: 'f1-seg--yellow', text: 'Amarelo · Mais lento' },
      { cls: 'f1-seg--pit', text: 'Box' }
    ];

    for (const item of legendItems) {
      const key = el('span', 'f1-minisec-key');
      key.appendChild(el('span', 'f1-minisec-swatch ' + item.cls));
      key.appendChild(document.createTextNode(item.text));
      legend.appendChild(key);
    }

    foot.appendChild(legend);
    if (showRef) {
      foot.appendChild(el('span', 'f1-dim', 'Barra inferior: referência'));
    }
    wrap.appendChild(foot);

    containerEl.appendChild(wrap);
  }

  /* ------------------------------------------------------------------------
     Export on window.F1Modules.telemetry
     ------------------------------------------------------------------------ */

  let releaseChart;
  function openChart(title, onClose) {
    releaseChart?.();
    releaseChart = onClose;
    const dialog = document.getElementById('chart-dialog');
    const content = document.getElementById('expanded-content');
    document.getElementById('expanded-title').textContent = title;
    document.getElementById('close-chart').onclick = () => dialog.close();
    dialog.onclick = event => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right ||
          event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    };
    content.replaceChildren();
    dialog.onclose = () => {
      if (dialog.open) return;
      releaseChart?.();
      releaseChart = null;
      content.replaceChildren();
    };
    dialog.showModal();
    return content;
  }

  function expand(initialMode, data) {
    let observer;
    const content = openChart('Comparação de voltas', () => observer?.disconnect());
    const legend = el('div', 'expanded-legend');
    const pilot = el('span', '', 'Piloto A · ' + data.pilot);
    const reference = el('span', '', 'Referência B · ' + data.reference);
    pilot.style.color = data.colorA;
    reference.style.color = data.colorB;
    legend.append(pilot, reference);
    const controls = el('div', 'expanded-modes');
    controls.setAttribute('role', 'group');
    controls.setAttribute('aria-label', 'Gráficos da comparação');
    const plots = el('div', 'expanded-plots');
    const location = el('output', 'compare-distance');
    controls.append(location);
    content.append(legend, controls, plots);

    const deltaValues = data.trace.map(sample => Math.abs(data.delta(sample[1]) ?? 0));
    const limit = Math.max(0.5, Math.ceil(deltaValues.reduce((a,b) => Math.max(a,b), 0) * 2) / 2);
    const metrics = {
      speed: {name:'Velocidade', unit:'km/h', index:2, min:0, max:360},
      delta: {name:'Delta', unit:'s', index:0, min:-limit, max:limit},
      rpm: {name:'RPM', unit:'rpm', index:6, min:0, max:13500}
    };
    let fraction = Math.min(1, Math.max(0, data.fraction));
    let guides = [];
    let mode;
    const format = (v, digits) => v == null ? '—' : v.toLocaleString('pt-BR', {maximumFractionDigits:digits});
    const distance = f => data.length > 0 ? format(f * data.length, 0) + ' m' : format(100 * f, 1) + '%';

    function move(f) {
      fraction = Math.min(1, Math.max(0, f));
      location.textContent = distance(fraction);
      for (const update of guides) update(fraction);
    }

    function drawPlot(metric, isDelta) {
      const section = el('section', 'expanded-plot');
      const head = el('div', 'expanded-plot-head');
      const output = el('output');
      head.append(el('h3', '', metric.name + ' · ' + metric.unit), output);
      section.append(head);
      plots.append(section);
      const chart = svgElNode(section, 'svg', {class:'comparison-svg', role:'img', 'aria-label':metric.name + ' por distância'});
      const w = chart.clientWidth, h = chart.clientHeight;
      if (w < 65 || h < 55) return;
      const left = 54, right = w - 16, top = 29, bottom = h - 23;
      const x = f => left + f * (right - left);
      const y = v => bottom - (v - metric.min) / (metric.max - metric.min) * (bottom - top);
      chart.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
      const line = (x1,y1,x2,y2,stroke) => svgElNode(chart,'line',{x1,y1,x2,y2,stroke});
      const label = (px,py,value,anchor) => svgElNode(chart,'text',{x:px,y:py,'text-anchor':anchor},value);
      let lastLabel = -Infinity;
      for (const [corner, f] of data.corners) {
        const px = x(f);
        line(px,top,px,bottom,'#2c2d32');
        const crowded = px - lastLabel < 24;
        label(px,crowded ? 24 : 12,'C'+corner,'middle');
        if (!crowded) lastLabel = px;
      }
      for (const value of [metric.min,(metric.min+metric.max)/2,metric.max]) {
        line(left,y(value),right,y(value),'#3b3c42');
        label(left-6,y(value)+4,format(value,1),'end');
      }
      for (const f of [0,0.25,0.5,0.75,1]) {
        label(x(f),h-5,distance(f),f===1?'end':f===0?'start':'middle');
      }
      function path(samples, color, get) {
        let previous = -1, d = '';
        for (const sample of samples) {
          const f = sample[1], v = get(sample);
          if (!Number.isFinite(v)) { previous = -1; continue; }
          d += (previous < 0 || f-previous > .036 ? 'M' : 'L') + x(f).toFixed(2) + ' ' + y(v).toFixed(2);
          previous = f;
        }
        svgElNode(chart,'path',{d,stroke:color,fill:'none','stroke-width':1.8});
      }
      if (isDelta) {
        path(data.base, data.colorB, () => 0);
        path(data.trace, data.colorA, sample => data.delta(sample[1]));
      } else {
        path(data.base,data.colorB,sample=>sample[metric.index]);
        path(data.trace,data.colorA,sample=>sample[metric.index]);
      }
      const guide = line(x(fraction),top,x(fraction),bottom,'#ebedf2');
      guide.setAttribute('stroke-dasharray','3 3');
      const marks = [data.colorA,data.colorB].map(fill => svgElNode(chart,'circle',{r:3,fill}));
      guides.push(f => {
        const a = data.atDistance(data.trace,f,metric.index), b = data.atDistance(data.base,f,metric.index);
        const difference = a == null || b == null ? null : a - b;
        const digits = isDelta ? 3 : 0;
        output.textContent = 'A ' + format(a,digits) + '   B ' + format(b,digits) + '   Δ ' +
          (difference > 0 ? '+' : '') + format(difference,digits) + ' ' + metric.unit;
        guide.setAttribute('x1',x(f)); guide.setAttribute('x2',x(f));
        const values = isDelta ? [difference,b == null ? null : 0] : [a,b];
        marks.forEach((dot,i) => {
          dot.style.display = values[i] == null ? 'none' : '';
          dot.setAttribute('cx',x(f)); dot.setAttribute('cy',y(values[i] ?? 0));
        });
      });
      function point(event) {
        move((event.clientX - chart.getBoundingClientRect().left - left) / (right-left));
        if (chart.hasPointerCapture(event.pointerId)) data.seek(fraction);
      }
      chart.onpointermove = point;
      chart.onpointerdown = event => {
        if (event.button !== 0) return;
        chart.setPointerCapture(event.pointerId);
        point(event);
      };
    }

    function draw() {
      if (!plots.isConnected) return;
      plots.replaceChildren();
      guides = [];
      for (const [key, metric] of Object.entries(metrics)) {
        if (mode === 'all' || mode === key) drawPlot(metric, key === 'delta');
      }
      move(fraction);
    }
    function choose(key) {
      mode = key;
      plots.style.setProperty('--plots', key === 'all' ? 3 : 1);
      for (const button of controls.querySelectorAll('button')) button.setAttribute('aria-pressed',String(button.dataset.mode === key));
      draw();
    }
    for (const [key, name] of Object.entries({speed:'Velocidade', delta:'Delta', rpm:'RPM', all:'Todos'})) {
      const button = el('button','',name);
      button.type = 'button';
      button.dataset.mode = key;
      button.onclick = () => choose(key);
      controls.insertBefore(button,location);
    }
    choose(initialMode);
    observer = new ResizeObserver(draw);
    observer.observe(plots);
  }

  global.F1Modules = global.F1Modules || {};
  global.F1Modules.telemetry = {
    openChart, expand,
    renderRPMChart,
    renderLapInsightStrip,
    renderMiniSectors,
    formatRPM
  };
})(typeof window !== 'undefined' ? window : globalThis);
