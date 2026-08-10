/**
 * POST /api/config
 * Body: { kind: 'event'|'reminder', once?: boolean, name?, slots?, times?, text? }
 * Fixed (once=false): commit to config.json via GitHub API.
 * once=true is handled client-side only — this endpoint rejects it.
 */
const REPO = 'mdimmers-webweit/lastwar-daily-anno';
const PATH = 'config.json';
const BRANCH = 'main';

export async function onRequestPost(context) {
  const token = context.env.GITHUB_TOKEN;
  if (!token) {
    return json({ ok: false, error: 'GITHUB_TOKEN is not set' }, 500);
  }

  let body;
  try {
    body = await context.request.json();
  } catch {
    return json({ ok: false, error: 'Invalid JSON' }, 400);
  }

  if (body.once) {
    return json({ ok: false, error: 'Today-only entries are stored in the browser, not the repo' }, 400);
  }

  const kind = body.kind;
  if (kind !== 'event' && kind !== 'reminder') {
    return json({ ok: false, error: 'kind must be event or reminder' }, 400);
  }

  try {
    const file = await getFile(token);
    const config = JSON.parse(new TextDecoder().decode(b64ToBytes(file.content)));

    if (kind === 'event') {
      const name = String(body.name || '').trim();
      if (!name) return json({ ok: false, error: 'Event name required' }, 400);
      const slots = Math.max(1, parseInt(body.slots, 10) || 1);
      const times = String(body.times || '').trim();
      const entry = { name, slots };
      if (times) entry.times = times;
      if (!Array.isArray(config.events)) config.events = [];
      if (config.events.some((e) => e.name === name)) {
        return json({ ok: false, error: 'Event already exists' }, 409);
      }
      config.events.push(entry);
    } else {
      const text = String(body.text || '').trim();
      if (!text) return json({ ok: false, error: 'Reminder text required' }, 400);
      if (!Array.isArray(config.reminders)) config.reminders = [];
      if (config.reminders.includes(text)) {
        return json({ ok: false, error: 'Reminder already exists' }, 409);
      }
      config.reminders.push(text);
    }

    const message =
      kind === 'event'
        ? `Add fixed event: ${body.name}`
        : `Add fixed reminder: ${String(body.text).slice(0, 60)}`;

    await putFile(token, file.sha, config, message);

    return json({ ok: true, data: { config, committed: true } });
  } catch (err) {
    return json({ ok: false, error: String(err.message || err) }, 502);
  }
}

async function getFile(token) {
  const res = await fetch(
    `https://api.github.com/repos/${REPO}/contents/${PATH}?ref=${BRANCH}`,
    {
      headers: {
        Accept: 'application/vnd.github+json',
        Authorization: `Bearer ${token}`,
        'User-Agent': 'dawn-daily-pages',
        'X-GitHub-Api-Version': '2022-11-28',
      },
    }
  );
  if (!res.ok) {
    throw new Error(`GitHub GET ${res.status}: ${await res.text()}`);
  }
  return res.json();
}

async function putFile(token, sha, config, message) {
  const content = bytesToB64(new TextEncoder().encode(JSON.stringify(config, null, 2) + '\n'));
  const res = await fetch(`https://api.github.com/repos/${REPO}/contents/${PATH}`, {
    method: 'PUT',
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: `Bearer ${token}`,
      'User-Agent': 'dawn-daily-pages',
      'X-GitHub-Api-Version': '2022-11-28',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      message,
      content,
      sha,
      branch: BRANCH,
    }),
  });
  if (!res.ok) {
    throw new Error(`GitHub PUT ${res.status}: ${await res.text()}`);
  }
  return res.json();
}

function b64ToBytes(b64) {
  const bin = atob(b64.replace(/\n/g, ''));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function bytesToB64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
}

function json(obj, status) {
  return new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}
