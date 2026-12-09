(function () {
  'use strict';

  const EMPTY = '—';
  const DRS_LIMIT = 1;
  const TRAFFIC_LIMIT = 2.5;
  const YELLOW_DURATION = 90;
  const FEED_LIMIT = 12;
  const COMPOUNDS = {
    SOFT: ['S', 'Soft'],
    MEDIUM: ['M', 'Medium'],
    HARD: ['H', 'Hard'],
    INTERMEDIATE: ['I', 'Intermediate'],
    WET: ['W', 'Wet']
  };
  const secondsFormat = new Intl.NumberFormat('en-US', {
    minimumFractionDigits: 2, maximumFractionDigits: 2
  });
  const gapFormat = new Intl.NumberFormat('en-US', {
    minimumFractionDigits: 3, maximumFractionDigits: 3
  });
  const CONTROL_LABELS = {
    BLACK_AND_WHITE: 'Black and White Flag',
    BLUE: 'Blue Flag',
    CHEQUERED: 'Chequered Flag',
    CLEAR: 'Track Clear',
    DOUBLE_YELLOW: 'Double Yellow Flags',
    GREEN: 'Green Flag',
    RED: 'Red Flag',
    SAFETYCAR: 'Safety Car',
    SC: 'Safety Car',
    VSC: 'Virtual Safety Car',
    YELLOW: 'Yellow Flag'
  };

  function number(value) {
    if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function positive(value) {
    const parsed = number(value);
    return parsed > 0 ? parsed : null;
  }

  function rows(value) {
    return Array.isArray(value) ? value : [];
  }

  function element(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content) node.textContent = content;
    return node;
  }

  function setText(node, content) {
    if (node.textContent !== content) node.textContent = content;
  }

  function seconds(value) {
    return value === null ? EMPTY : secondsFormat.format(value) + 's';
  }

  function lapTime(value) {
    const ms = Math.round(value * 1000);
    return Math.floor(ms / 60000) + ':' +
      String(Math.floor(ms / 1000) % 60).padStart(2, '0') + '.' +
      String(ms % 1000).padStart(3, '0');
  }

  function raceClock(value) {
    const elapsed = Math.floor(Math.abs(value));
    return (value < 0 ? '−' : '') + Math.floor(elapsed / 60) + ':' +
      String(elapsed % 60).padStart(2, '0');
  }

  // Returns the first index strictly after the requested time, including tied samples.
  function upperBound(series, time) {
    let low = 0;
    let high = series.length;
    while (low < high) {
      const mid = (low + high) >>> 1;
      if (series[mid].tS <= time) low = mid + 1;
      else high = mid;
    }
    return low;
  }

  function latest(series, time) {
    return series[upperBound(series, time) - 1];
  }

  function sortByTime(series) {
    return series.sort((a, b) => a.tS - b.tS);
  }

  function timed(source, field = 'tS') {
    return sortByTime(rows(source).flatMap(row => {
      const tS = number(row[field]);
      return tS === null ? [] : [{ ...row, tS }];
    }));
  }

  function groupByDriver(series) {
    const grouped = new Map();
    for (const row of series) {
      const driver = positive(row.driver);
      if (driver === null) continue;
      if (!grouped.has(driver)) grouped.set(driver, []);
      grouped.get(driver).push(row);
    }
    return grouped;
  }

  function drs(interval) {
    return interval > 0 && interval < DRS_LIMIT;
  }

  function normalized(value) {
    return String(value ?? '').trim().toUpperCase().replaceAll('_', ' ');
  }

  function controlAction(event) {
    const category = normalized(event.category);
    const flag = normalized(event.flag);
    const message = normalized(event.message);
    const signal = [category, flag, message].join(' ');
    const kind = /\b(VIRTUAL ?SAFETY ?CAR|VSC)\b/.test(signal) ? 'vsc' : 'sc';
    const isSafetyCar = /\b(SAFETY ?CAR|VSC|SC)\b/.test(signal);

    if (/\bTRACK CLEAR\b/.test(message) || flag === 'GREEN' || message === 'GREEN FLAG') return 'green';
    if (flag === 'RED' || flag === 'CHEQUERED' || /\bRED FLAG\b/.test(message)) return 'stop';
    if (isSafetyCar && /\b(DEPLOYED|DEPLOYMENT)\b/.test(message)) return kind;
    if (isSafetyCar && /\b(ENDED|WITHDRAWN|RECALLED|IN PIT LANE)\b/.test(message)) return kind + '-clear';
    if (/^(VIRTUAL ?SAFETY ?CAR|SAFETY ?CAR|VSC|SC)$/.test(flag)) return kind;
    if (/\bYELLOW\b/.test(flag) || /^(DOUBLE )?YELLOW( FLAG)?\b/.test(message)) return 'yellow';
    return '';
  }

  function controlScope(event) {
    const sector = event.sector ?? /\bSECTOR\s+(\d+)/i.exec(event.message ?? '')?.[1];
    if (sector != null) return 'sector-' + sector;
    return normalized(event.scope) === 'SECTOR' ? 'sector' : 'track';
  }

  function cautionTimeline(control) {
    const active = new Map();
    const expiry = control.filter(event => controlAction(event) === 'yellow').map(event => ({
      tS: event.tS + YELLOW_DURATION, expired: event
    }));
    const events = sortByTime([...expiry, ...control]);
    const timeline = [];

    for (const event of events) {
      const expired = event.expired;
      const action = expired ? '' : controlAction(event);
      const scope = controlScope(expired ?? event);
      const yellowKey = 'yellow-' + scope;
      if (expired) {
        if (active.get(yellowKey)?.event !== expired) continue;
        active.delete(yellowKey);
      } else if (action === 'stop' || (action === 'green' && scope === 'track')) {
        active.clear();
      } else if (action === 'green') {
        active.delete(yellowKey);
        active.delete('yellow-sector');
      } else if (action.endsWith('-clear')) {
        active.delete(action.slice(0, -6));
      } else if (action === 'sc' || action === 'vsc') {
        active.delete(action === 'sc' ? 'vsc' : 'sc');
        active.set(action, { kind: action, event });
      } else if (action === 'yellow') {
        active.delete(yellowKey);
        active.set(yellowKey, { kind: action, event });
      } else {
        continue;
      }

      const banner = active.get('sc') ?? active.get('vsc') ?? Array.from(active.values()).at(-1);
      timeline.push({ tS: event.tS, banner });
    }
    return timeline;
  }

  function cleanLap(lap, end, pits, cautions) {
    if (lap.lap <= 1 || lap.pitOut) return false;
    if ((latest(pits, end)?.tS ?? -Infinity) >= lap.tS) return false;
    // A caution anywhere on the lap spoils the sample, even if green returns before the finish.
    const firstChange = upperBound(cautions, lap.tS);
    if (cautions[firstChange - 1]?.banner) return false;
    for (let index = firstChange; cautions[index]?.tS < end; index++) {
      if (cautions[index].banner) return false;
    }
    return true;
  }

  function rollingPace(series) {
    return series.map((lap, index) => {
      const sample = series.slice(Math.max(0, index - 4), index + 1);
      const average = sample.length >= 3
        ? sample.reduce((sum, row) => sum + row.duration / sample.length, 0)
        : null;
      return { tS: lap.tS, average };
    });
  }

  function buildModel(meta) {
    const control = timed(meta.raceControl);
    const cautions = cautionTimeline(control);
    const pits = timed(meta.pitStops);
    const overtakeByDriver = new Map();
    const model = {
      cautions,
      laneSamples: pits.filter(p => p.laneDuration > 10 && p.laneDuration < 60),
      drivers: new Map(),
      feed: [],
      overtakeByDriver
    };
    const positions = groupByDriver(timed(meta.positions));
    const intervals = groupByDriver(timed(meta.intervals));
    const starts = groupByDriver(timed(meta.laps, 'startS').filter(row => positive(row.lap) !== null));
    const pitGroups = groupByDriver(pits);
    const stints = groupByDriver(timed(meta.stints, 'lapStart'));

    for (const raw of rows(meta.drivers)) {
      const id = positive(raw.number);
      if (id === null || model.drivers.has(id)) continue;
      const driverPits = pitGroups.get(id) ?? [];
      const driverStarts = starts.get(id) ?? [];
      const driverStints = stints.get(id) ?? [];
      const tyreChanges = new Map();
      for (const pit of driverPits) {
        const lap = positive(pit.lap);
        if (lap !== null) tyreChanges.set(lap, pit.tS);
      }
      const completed = [];
      const clean = [];
      for (const lap of driverStarts) {
        const duration = positive(lap.duration);
        if (duration === null || !Number.isFinite(lap.tS + duration)) continue;
        const finish = { tS: lap.tS + duration, duration };
        completed.push(finish);
        if (cleanLap(lap, finish.tS, driverPits, cautions)) clean.push(finish);
      }
      model.drivers.set(id, {
        id, name: raw.name, team: raw.team,
        label: String(raw.acronym || raw.name || id),
        colour: /^#?(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(raw.teamColour ?? '')
          ? '#' + raw.teamColour.replace(/^#/, '') : '',
        positions: positions.get(id) ?? [],
        intervals: intervals.get(id) ?? [],
        starts: driverStarts,
        stints: driverStints,
        tyreChanges,
        completed: sortByTime(completed),
        pace: rollingPace(sortByTime(clean))
      });
    }

    const label = id => model.drivers.get(positive(id))?.label ?? String(id ?? EMPTY);
    const pushEvent = (source, kind, message) => model.feed.push({ tS: source.tS, kind, message });
    for (const event of control) {
      const fallback = event.flag || event.category || '';
      const key = normalized(fallback).replaceAll(' ', '_');
      const message = event.message || (Object.hasOwn(CONTROL_LABELS, key) ? CONTROL_LABELS[key] : fallback);
      pushEvent(event, 'Race Control', String(message || 'Race Control update'));
    }
    for (const stop of pits) {
      const duration = positive(stop.stopDuration);
      pushEvent(stop, 'Pit Stop', label(stop.driver) + ' made a pit stop' +
        (duration !== null ? ' in ' + seconds(duration) : '') + '.');
    }
    for (const driver of model.drivers.values()) {
      let previousInterval = null;
      for (const sample of driver.intervals) {
        const interval = number(sample.intervalS);
        if (previousInterval >= DRS_LIMIT && drs(interval)) {
          pushEvent(sample, 'DRS', driver.label + ' entered DRS range (' + seconds(interval) + ').');
        }
        previousInterval = interval;
      }
    }
    for (const overtake of timed(meta.overtakes)) {
      const position = positive(overtake.position);
      const event = {
        tS: overtake.tS, kind: 'Overtake',
        message: label(overtake.overtaking) + ' overtook ' + label(overtake.overtaken) +
          (position === null ? '.' : ' for P' + position + '.')
      };
      for (const id of new Set([positive(overtake.overtaking), positive(overtake.overtaken)])) {
        if (id === null) continue;
        if (!overtakeByDriver.has(id)) overtakeByDriver.set(id, []);
        overtakeByDriver.get(id).push(event);
      }
    }
    sortByTime(model.feed);
    return model;
  }

  function tyreAt(driver, time) {
    const lap = latest(driver.starts, time);
    if (!lap) return { compound: '', age: null };
    const lapNumber = positive(lap.lap);
    let stint = latest(driver.stints, lapNumber);
    if (stint && time < (driver.tyreChanges.get(stint.tS) ?? -Infinity)) {
      // A lap can start before the recorded tyre change on that same lap.
      const previous = driver.stints[driver.stints.indexOf(stint) - 1];
      return previous
        ? { compound: normalized(previous.compound), age: (number(previous.tyreAge) ?? 0) + lapNumber - previous.tS }
        : { compound: '', age: null };
    }
    if (stint && lapNumber > (positive(stint.lapEnd) ?? Infinity)) stint = null;
    return {
      compound: normalized(stint?.compound ?? lap.compound),
      age: stint ? (number(stint.tyreAge) ?? 0) + lapNumber - stint.tS : null
    };
  }

  function carAt(driver, time) {
    const position = positive(latest(driver.positions, time)?.position);
    const interval = latest(driver.intervals, time);
    const raw = String(interval?.gapRaw ?? '').trim();
    const lapped = /^\+?\s*\d+\s*L(?:APS?|TAS?)?$/i.test(raw) || /^\+?\s*\d+\s+VOLTAS?$/i.test(raw);
    return {
      driver, position, lapped,
      gap: position === 1 ? 0 : lapped ? null : number(interval?.gapS),
      raw,
      interval: position === 1 ? null : number(interval?.intervalS)
    };
  }

  function card(title, className, estimate = false) {
    const panel = element('section', 'ls-card ' + className);
    const heading = element('div', 'ls-card-heading');
    heading.append(element('h2', 'ls-title', title));
    if (estimate) heading.append(element('span', 'ls-estimate', 'Estimate'));
    panel.append(heading);
    return panel;
  }

  function timingTower(drivers, onSelectDriver) {
    const panel = card('Timing Tower', 'ls-tower');
    const scroll = element('div', 'ls-table-scroll');
    const table = element('table', 'ls-table');
    const header = element('tr');
    for (const title of ['Pos.', 'Driver', 'Tyre', 'Interval', 'Gap', 'Last Lap']) {
      const cell = element('th', '', title);
      cell.scope = 'col';
      header.append(cell);
    }
    const head = element('thead');
    head.append(header);
    const body = element('tbody');
    table.append(head, body);
    scroll.append(table);
    panel.append(scroll);
    const views = new Map();

    for (const driver of drivers.values()) {
      const row = element('tr', 'ls-row');
      const cells = Array.from({ length: 6 }, () => element('td'));
      row.append(...cells);
      const button = element('button', 'ls-driver', driver.label);
      button.type = 'button';
      button.title = [driver.name, driver.team].filter(Boolean).join(' · ');
      button.setAttribute('aria-label', 'Select ' + (driver.name || driver.label));
      if (driver.colour) button.style.setProperty('--ls-team', driver.colour);
      cells[1].append(button);
      row.addEventListener('click', () => onSelectDriver?.(driver.id));
      const compound = element('span', 'ls-compound');
      const age = element('span', 'ls-age');
      cells[2].className = 'ls-tyre';
      cells[2].append(compound, age);
      const interval = element('span');
      const drsBadge = element('span', 'ls-drs', 'DRS');
      cells[3].append(interval, drsBadge);
      views.set(driver.id, { row, cells, compound, age, interval, drsBadge });
      body.append(row);
    }

    function render(cars, time, a, b) {
      cars.forEach((car, index) => {
        const { driver, position, interval, gap, raw } = car;
        const { row, cells, compound, age, interval: intervalNode, drsBadge } = views.get(driver.id);
        const tyre = tyreAt(driver, time);
        const spec = Object.hasOwn(COMPOUNDS, tyre.compound) ? COMPOUNDS[tyre.compound] : null;
        const complete = latest(driver.completed, time);
        const role = driver.id === a ? 'a' : driver.id === b ? 'b' : '';
        if (row.dataset.selection !== role) row.dataset.selection = role;
        const compoundKey = spec ? tyre.compound : '';
        if (compound.dataset.compound !== compoundKey) {
          compound.dataset.compound = compoundKey;
          compound.title = spec?.[1] ?? 'Compound unavailable';
        }
        setText(cells[0], position === null ? EMPTY : String(position));
        setText(compound, spec?.[0] ?? EMPTY);
        setText(age, tyre.age === null ? EMPTY : Math.max(0, tyre.age) + 'L');
        const gapLabel = raw.replace(/\b(\d+)\s+VOLTAS?$/i, (_, laps) =>
          laps + (laps === '1' ? ' lap' : ' laps')
        );
        setText(intervalNode, interval === null ? EMPTY : gapFormat.format(interval) + 's');
        const gapText = gap === null ? gapLabel || EMPTY : (gap > 0 ? '+' : '') + gapFormat.format(gap) + 's';
        setText(cells[4], position === 1 ? 'Leader' : gapText);
        setText(cells[5], complete ? lapTime(complete.duration) : EMPTY);
        const badgeHidden = !drs(interval);
        if (drsBadge.hidden !== badgeHidden) drsBadge.hidden = badgeHidden;
        if (body.children[index] !== row) body.insertBefore(row, body.children[index] ?? null);
      });
    }
    return { panel, render };
  }

  function estimateView(title, cls) {
    const panel = card(title, cls, true);
    const value = element('p', 'ls-metric', EMPTY);
    const detail = element('p', 'ls-detail');
    const note = element('p', 'ls-note');
    panel.append(value, detail, note);

    function render(metric, description, context = '', tone = '') {
      setText(value, metric);
      setText(detail, description);
      setText(note, context);
      if (value.dataset.tone !== tone) value.dataset.tone = tone;
    }
    return { panel, render };
  }

  function renderPit(view, cars, selected, laneLoss) {
    if (!selected || selected.position === null || selected.gap === null) {
      view.render(EMPTY, 'Waiting for the monitored driver’s position and gap.');
      return;
    }

    const projectedGap = selected.gap + laneLoss;
    const rivals = cars.filter(car => car !== selected && car.position !== null);
    const measured = rivals.filter(car => car.gap !== null && car.gap <= projectedGap);
    const unknown = rivals.some(car => car.gap === null && !car.lapped);
    const classified = new Set(rivals.map(car => car.position));
    classified.add(selected.position);
    const completeOrder = classified.size === rivals.length + 1 &&
      Math.max(...classified) === classified.size;
    const context = 'Estimated pit lane time loss: ' + seconds(laneLoss);
    if (unknown || !completeOrder) {
      view.render(EMPTY, 'Waiting for gaps and running order to estimate the rejoin position.', context);
      return;
    }

    const ahead = measured.at(-1);
    const behind = rivals.find(car => car.gap > projectedGap || car.lapped);
    const frontGap = ahead ? projectedGap - ahead.gap : Infinity;
    const rearGap = behind && !behind.lapped ? behind.gap - projectedGap : Infinity;
    const nearest = Math.min(frontGap, rearGap);
    const neighbors = [
      ahead && 'Behind ' + ahead.driver.label,
      behind && 'ahead of ' + behind.driver.label
    ].filter(Boolean).join(' · ');
    const traffic = nearest > TRAFFIC_LIMIT ? 'Clean air' : 'Traffic';
    const trafficDetail = Number.isFinite(nearest) ? traffic + ' (' + seconds(nearest) + ')' : traffic;
    view.render('P' + selected.position + ' → P' + (measured.length + 1),
      neighbors || 'No nearby cars in the running order.', trafficDetail + ' · ' + context,
      nearest > TRAFFIC_LIMIT ? 'gain' : 'loss');
  }

  function renderPace(view, cars, selected, rival, time) {
    const ahead = selected?.position > 1
      ? cars.find(car => car.position === selected.position - 1) : null;
    const target = ahead ?? (rival !== selected ? rival : null);
    if (!selected || !target) {
      view.render(EMPTY, 'Waiting for a car ahead or a selected rival.');
      return;
    }

    const average = latest(selected.driver.pace, time)?.average ?? null;
    const benchmark = latest(target.driver.pace, time)?.average ?? null;
    const label = selected.driver.label + ' vs ' + target.driver.label;
    if (average === null || benchmark === null) {
      view.render(EMPTY, label, 'At least three clean laps per driver are needed.');
      return;
    }

    const delta = average - benchmark;
    const result = (delta < 0 ? '−' : delta > 0 ? '+' : '') + seconds(Math.abs(delta)) + '/lap';
    let gap = null;
    if (target === ahead && !selected.lapped && selected.interval > 0) gap = selected.interval;
    else if (selected.gap !== null && target.gap !== null) gap = selected.gap - target.gap;
    let projection = 'No gap available for the projection.';
    if (gap !== null) {
      if (gap <= 0) projection = 'Target car already caught.';
      else if (delta >= 0) projection = gap < DRS_LIMIT ? 'In DRS range.' : 'The target car will stay ahead at the current pace.';
      else {
        const toCatch = Math.ceil(gap / -delta);
        const toDrs = Math.floor((gap - DRS_LIMIT) / -delta) + 1;
        const drsProjection = gap < DRS_LIMIT ? 'In DRS range' : 'DRS in ' + toDrs + (toDrs === 1 ? ' lap' : ' laps');
        projection = drsProjection + ' · Catch in ' + toCatch + (toCatch === 1 ? ' lap.' : ' laps.');
      }
    }

    view.render(result, label, projection, delta < 0 ? 'gain' : delta > 0 ? 'loss' : '');
  }

  function ticker(model) {
    const banner = element('div', 'ls-banner');
    banner.hidden = true;
    banner.setAttribute('role', 'status');
    const title = element('strong', 'ls-banner-title');
    const message = element('span', 'ls-banner-message');
    banner.append(title, message);
    const panel = card('Live Alerts', 'ls-alerts');
    const list = element('ol', 'ls-feed');
    const empty = element('p', 'ls-detail', 'No alerts at this point in the session.');
    panel.append(list, empty);
    let previous = [];
    const nodes = new WeakMap();

    function render(time, a, b) {
      const status = latest(model.cautions, time)?.banner;
      const bannerHidden = !status;
      if (banner.hidden !== bannerHidden) banner.hidden = bannerHidden;
      if (status) {
        if (banner.dataset.kind !== status.kind) banner.dataset.kind = status.kind;
        const label = { sc: 'Safety Car', vsc: 'Virtual Safety Car', yellow: 'Yellow Flag' }[status.kind];
        setText(title, label);
        setText(message, String(status.event.message ?? ''));
      }

      const sources = [model.feed, model.overtakeByDriver.get(a) ?? [], model.overtakeByDriver.get(b) ?? []];
      const entries = new Set();
      for (const source of sources) {
        const end = upperBound(source, time);
        for (const entry of source.slice(Math.max(0, end - FEED_LIMIT), end)) entries.add(entry);
      }
      const visible = Array.from(entries).sort((left, right) => right.tS - left.tS).slice(0, FEED_LIMIT);
      if (visible.length === previous.length && visible.every((entry, index) => entry === previous[index])) return;
      previous = visible;
      empty.hidden = visible.length > 0;
      visible.forEach((entry, index) => {
        if (!nodes.has(entry)) {
          const row = element('li', 'ls-event');
          row.append(element('span', 'ls-event-time', raceClock(entry.tS)),
            element('span', 'ls-event-type', entry.kind), element('span', 'ls-event-text', entry.message));
          nodes.set(entry, row);
        }
        const row = nodes.get(entry);
        if (list.children[index] !== row) list.insertBefore(row, list.children[index] ?? null);
      });
      while (list.children.length > visible.length) list.lastElementChild.remove();
    }
    return { banner, panel, render };
  }

  function mount(containerEl, { meta = {}, onSelectDriver, slots } = {}) {
    const model = buildModel(meta ?? {});
    const tower = timingTower(model.drivers, onSelectDriver);
    const pit = estimateView('Pit Window', 'ls-pit');
    const pace = estimateView('Pace Trend & Catch-up', 'ls-pace');
    const alerts = ticker(model);
    const drivers = Array.from(model.drivers.values());

    if (slots && (slots.tower || slots.pit || slots.pace || slots.alerts)) {
      if (slots.tower) {
        slots.tower.classList.add('ls-root');
        slots.tower.replaceChildren(tower.panel);
      }
      if (slots.pit) {
        slots.pit.classList.add('ls-root');
        slots.pit.replaceChildren(pit.panel);
      }
      if (slots.pace) {
        slots.pace.classList.add('ls-root');
        slots.pace.replaceChildren(pace.panel);
      }
      if (slots.alerts) {
        slots.alerts.classList.add('ls-root', 'ls-alerts-slot');
        slots.alerts.replaceChildren(alerts.banner, alerts.panel);
      }
    } else if (containerEl) {
      const root = element('div', 'ls-root');
      const grid = element('div', 'ls-grid');
      const sidebar = element('div', 'ls-sidebar');
      sidebar.append(pit.panel, pace.panel, alerts.panel);
      grid.append(tower.panel, sidebar);
      root.append(alerts.banner, grid);
      containerEl.replaceChildren(root);
    }

    function update(snapshot) {
      const time = number(snapshot?.displayTimeS) ?? -Infinity;
      const a = positive(snapshot?.driverA);
      const b = positive(snapshot?.driverB);
      const cars = drivers.map(driver => carAt(driver, time));
      cars.sort((left, right) => (left.position ?? Infinity) - (right.position ?? Infinity));
      const selected = cars.find(car => car.driver.id === a);
      const rival = cars.find(car => car.driver.id === b);
      tower.render(cars, time, a, b);
      const observed = model.laneSamples.slice(0, upperBound(model.laneSamples, time));
      const loss = observed.length ? observed.reduce((sum, p) => sum + p.laneDuration, 0) / observed.length : null;
      if (loss === null) pit.render(EMPTY, 'Waiting for the first pit lane transit.');
      else renderPit(pit, cars, selected, loss);
      renderPace(pace, cars, selected, rival, time);
      alerts.render(time, a, b);
    }

    update();
    return { update };
  }

  window.F1Modules = window.F1Modules || {};
  window.F1Modules.liveStrategy = { mount };
}());
