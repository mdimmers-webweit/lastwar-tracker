const STORAGE_KEY = 'dawn-daily-once';

let config = null;
let lastAddMessage = '';

function esc(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function showError(msg) {
  const el = document.getElementById('bootErr');
  el.hidden = false;
  el.textContent = msg;
}

function serverNow(offsetHours) {
  const now = new Date();
  const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
  return new Date(utcMs + Number(offsetHours) * 3600000);
}

function formatDateYmd(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function loadOnce(today) {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
    if (raw.date !== today) return { events: [], reminders: [] };
    return {
      events: Array.isArray(raw.events) ? raw.events : [],
      reminders: Array.isArray(raw.reminders) ? raw.reminders : [],
    };
  } catch {
    return { events: [], reminders: [] };
  }
}

function saveOnce(today, once) {
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({ date: today, events: once.events, reminders: once.reminders })
  );
}

function dayMeta(dow) {
  return (
    config.days[String(dow)] || {
      name: 'DAY',
      vsTasks: '—',
      target: '',
      trucks: '',
    }
  );
}

function mergedLists(today) {
  const once = loadOnce(today);
  const events = [
    ...(config.events || []).map((e) => ({
      name: e.name,
      slots: Math.max(1, Number(e.slots) || 1),
      times: parseTimes(e.times || e.defaultTimes),
      once: false,
    })),
    ...once.events.map((e) => ({
      name: e.name,
      slots: Math.max(1, Number(e.slots) || 1),
      times: parseTimes(e.times),
      once: true,
    })),
  ];
  const reminders = [
    ...(config.reminders || []).map((text) => ({ text, once: false })),
    ...once.reminders.map((text) => ({ text, once: true })),
  ];
  return { events, reminders, once };
}

function parseTimes(cell) {
  if (Array.isArray(cell)) return cell.filter(Boolean);
  const s = String(cell == null ? '' : cell).trim();
  if (!s) return [];
  return s.split(/[\/|,;\s]+/).filter(Boolean);
}

function render() {
  const today = formatDateYmd(serverNow(config.serverUtcOffset));
  const now = serverNow(config.serverUtcOffset);
  const meta = dayMeta(now.getDay());
  document.getElementById('dayMeta').textContent = `${meta.name} · ST ${today}`;

  const { events, reminders } = mergedLists(today);
  const app = document.getElementById('app');
  app.className = '';
  app.innerHTML = `
    <div class="panel">
      <h2>Mode</h2>
      <div class="row">
        <label class="opt"><input type="radio" name="mode" value="push" checked> Push (≥7.2M)</label>
        <label class="opt"><input type="radio" name="mode" value="save"> Save (3.6 / 7.2M)</label>
      </div>
    </div>

    <div class="panel">
      <h2>Events (ST)</h2>
      <div id="evtList">${renderEvents(events)}</div>
    </div>

    <div class="panel">
      <h2>Reminders</h2>
      <div id="remList">${renderReminders(reminders)}</div>
      <textarea id="extra" rows="2" placeholder="Extra reminders (one per line)" style="margin-top:8px"></textarea>
    </div>

    <div class="panel">
      <h2>Add</h2>
      <p class="muted">Fixed commits to <code>config.json</code> on GitHub (site redeploys shortly). Today only stays in this browser.</p>
      <div class="add-grid">
        <div class="add-box">
          <strong>Event</strong>
          <div class="fields">
            <input type="text" id="evName" placeholder="Name">
            <input type="number" id="evSlots" min="1" max="5" value="1" style="width:64px" title="Time slots">
            <input type="text" id="evTimes" placeholder="Times e.g. 18:00/20:00">
          </div>
          <div class="row">
            <label class="opt"><input type="radio" name="evScope" value="fix" checked> Fixed</label>
            <label class="opt"><input type="radio" name="evScope" value="once"> Today only</label>
            <button type="button" id="btnAddEvent">Add event</button>
          </div>
        </div>
        <div class="add-box">
          <strong>Reminder</strong>
          <div class="fields">
            <input type="text" id="remText" placeholder="Reminder text">
          </div>
          <div class="row">
            <label class="opt"><input type="radio" name="remScope" value="fix" checked> Fixed</label>
            <label class="opt"><input type="radio" name="remScope" value="once"> Today only</label>
            <button type="button" id="btnAddRem">Add reminder</button>
          </div>
        </div>
      </div>
      <p id="addStatus" class="muted" style="margin:8px 0 0">${esc(lastAddMessage)}</p>
    </div>

    <div class="panel">
      <h2>Announcement</h2>
      <div class="actions">
        <button type="button" class="primary" id="btnBuild">Build</button>
        <button type="button" id="btnCopy" disabled>Copy</button>
        <button type="button" id="btnTest">Test shiny</button>
      </div>
      <textarea id="out" rows="10" readonly style="margin-top:10px" placeholder="Build to generate…"></textarea>
      <p id="cnt"></p>
      <pre id="diag" class="err" hidden></pre>
    </div>
  `;

  document.getElementById('btnBuild').onclick = onBuild;
  document.getElementById('btnCopy').onclick = onCopy;
  document.getElementById('btnTest').onclick = onTestShiny;
  document.getElementById('btnAddEvent').onclick = onAddEvent;
  document.getElementById('btnAddRem').onclick = onAddReminder;
}

function renderEvents(events) {
  if (!events.length) return '<p class="muted">No events.</p>';
  return events
    .map((e) => {
      let times = '';
      for (let i = 0; i < e.slots; i++) {
        const v = (e.times && e.times[i]) || '';
        times += `<input type="time" class="evttime" value="${esc(v)}">`;
      }
      const badge = e.once ? '<span class="badge">today</span>' : '';
      return `<label class="opt block">
        <input type="checkbox" class="evt" data-name="${esc(e.name)}">
        <span>${esc(e.name)}${badge}</span>${times}
      </label>`;
    })
    .join('');
}

function renderReminders(reminders) {
  if (!reminders.length) return '<p class="muted">No reminders.</p>';
  return reminders
    .map((r) => {
      const badge = r.once ? '<span class="badge">today</span>' : '';
      return `<label class="opt">
        <input type="checkbox" class="rem" value="${esc(r.text)}">
        <span>${esc(r.text)}${badge}</span>
      </label>`;
    })
    .join('');
}

function gatherEvents() {
  const res = [];
  document.querySelectorAll('.evt').forEach((c) => {
    if (!c.checked) return;
    const ts = [...c.parentNode.querySelectorAll('.evttime')]
      .map((i) => i.value)
      .filter(Boolean);
    res.push(c.getAttribute('data-name') + (ts.length ? ' ' + ts.join('/') : ''));
  });
  return res;
}

function gatherReminders() {
  const rem = [...document.querySelectorAll('.rem:checked')].map((c) => c.value);
  document
    .getElementById('extra')
    .value.split('\n')
    .forEach((l) => {
      l = l.trim();
      if (l) rem.push(l);
    });
  return rem;
}

async function fetchShinyList() {
  const res = await fetch('/api/shiny');
  const json = await res.json();
  if (!json.ok) throw new Error(json.error || 'Shiny fetch failed');
  return json.data.list;
}

async function onBuild() {
  const btn = document.getElementById('btnBuild');
  btn.disabled = true;
  try {
    const mode = document.querySelector('input[name=mode]:checked').value;
    const now = serverNow(config.serverUtcOffset);
    const todayMeta = dayMeta(now.getDay());
    const tomorrowMeta = dayMeta((now.getDay() + 1) % 7);
    const target = todayMeta.target || config.targets[mode] || config.targets.push;
    let shinyList = null;
    try {
      shinyList = await fetchShinyList();
    } catch {
      shinyList = null;
    }
    const events = gatherEvents();
    const reminders = gatherReminders();
    const evtStr = events.length ? events.join(' | ') : config.base.events;
    const remStr = reminders.length ? reminders.join(' | ') : config.base.reminders;

    const text = [
      `${config.base.title} — ${todayMeta.name}`,
      `▸VS Target: ${target}`,
      `▸VS Tasks: ${todayMeta.vsTasks}`,
      `▸Tomorrow (${tomorrowMeta.name}): ${tomorrowMeta.vsTasks}`,
      `▸Shiny Servers: ${shinyList || todayMeta.shiny || config.base.shiny}`,
      `▸Trucks: ${todayMeta.trucks || config.base.trucks}`,
      `▸Events (ST): ${evtStr}`,
      `▸Reminders: ${remStr}`,
    ].join('\n');

    const out = document.getElementById('out');
    out.value = text;
    document.getElementById('btnCopy').disabled = !text;
    const n = text.length;
    const cnt = document.getElementById('cnt');
    cnt.textContent = `Characters: ${n}${n > 500 ? '  — over 500' : '  — ok'}`;
    cnt.className = n > 500 ? 'warn' : 'ok';
  } catch (err) {
    showError(String(err.message || err));
  } finally {
    btn.disabled = false;
  }
}

async function onCopy() {
  const t = document.getElementById('out');
  try {
    await navigator.clipboard.writeText(t.value);
  } catch {
    t.select();
    document.execCommand('copy');
  }
  const cnt = document.getElementById('cnt');
  cnt.textContent = `Copied (${t.value.length} chars)`;
  cnt.className = 'ok';
}

async function onAddEvent() {
  const name = document.getElementById('evName').value.trim();
  if (!name) {
    showError('Event name required');
    return;
  }
  const once = document.querySelector('input[name=evScope]:checked').value === 'once';
  const slots = document.getElementById('evSlots').value;
  const times = document.getElementById('evTimes').value;
  const status = document.getElementById('addStatus');

  if (once) {
    const today = formatDateYmd(serverNow(config.serverUtcOffset));
    const store = loadOnce(today);
    store.events.push({ name, slots, times });
    saveOnce(today, store);
    document.getElementById('bootErr').hidden = true;
    lastAddMessage = 'Added for today (this browser).';
    render();
    return;
  }

  lastAddMessage = 'Saving fixed event to GitHub…';
  render();
  try {
    const res = await fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'event', name, slots, times, once: false }),
    });
    const json = await res.json();
    if (!json.ok) throw new Error(json.error || 'Save failed');
    config = json.data.config;
    document.getElementById('bootErr').hidden = true;
    lastAddMessage = 'Fixed event committed — Pages will redeploy in ~1 min.';
    render();
  } catch (err) {
    showError(String(err.message || err));
    lastAddMessage = '';
    render();
  }
}

async function onAddReminder() {
  const text = document.getElementById('remText').value.trim();
  if (!text) {
    showError('Reminder text required');
    return;
  }
  const once = document.querySelector('input[name=remScope]:checked').value === 'once';

  if (once) {
    const today = formatDateYmd(serverNow(config.serverUtcOffset));
    const store = loadOnce(today);
    store.reminders.push(text);
    saveOnce(today, store);
    document.getElementById('bootErr').hidden = true;
    lastAddMessage = 'Added for today (this browser).';
    render();
    return;
  }

  lastAddMessage = 'Saving fixed reminder to GitHub…';
  render();
  try {
    const res = await fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'reminder', text, once: false }),
    });
    const json = await res.json();
    if (!json.ok) throw new Error(json.error || 'Save failed');
    config = json.data.config;
    document.getElementById('bootErr').hidden = true;
    lastAddMessage = 'Fixed reminder committed — Pages will redeploy in ~1 min.';
    render();
  } catch (err) {
    showError(String(err.message || err));
    lastAddMessage = '';
    render();
  }
}

async function onTestShiny() {
  const diag = document.getElementById('diag');
  diag.hidden = false;
  diag.textContent = 'Testing…';
  try {
    const list = await fetchShinyList();
    diag.textContent = list ? list : '(no shiny servers today)';
  } catch (err) {
    diag.textContent = String(err.message || err);
  }
}

fetch('/config.json')
  .then((r) => {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  })
  .then((cfg) => {
    config = cfg;
    render();
  })
  .catch((err) => {
    document.getElementById('app').textContent = '';
    showError('Failed to load config.json: ' + (err.message || err));
  });
