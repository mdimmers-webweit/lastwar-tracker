/** Proxy shiny API (avoids browser CORS). GET /api/shiny */
export async function onRequest(context) {
  let config;
  try {
    const origin = new URL(context.request.url).origin;
    const res = await fetch(`${origin}/config.json`, { cf: { cacheTtl: 60 } });
    config = await res.json();
  } catch (err) {
    return json({ ok: false, error: 'Failed to load config.json: ' + err }, 500);
  }

  const url = config.shinyApiUrl;
  if (!url) return json({ ok: false, error: 'shinyApiUrl missing in config.json' }, 500);

  try {
    const resp = await fetch(url, {
      headers: { 'User-Agent': 'Mozilla/5.0', Accept: 'application/json' },
    });
    if (!resp.ok) {
      return json({ ok: false, error: 'Upstream HTTP ' + resp.status }, 502);
    }
    const body = await resp.json();
    const ids = (body.rows || [])
      .filter((r) => r.shinyTasks && r.shinyTasks.hasToday && r.shinyTasks.phase === 'today')
      .map((r) => r.id)
      .sort((a, b) => a - b)
      .map((id) => String(id).replace(/^15/, '#'));
    return json({ ok: true, data: { list: ids.length ? ids.join(', ') : null } });
  } catch (err) {
    return json({ ok: false, error: String(err) }, 502);
  }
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
