# Deploy-Pfad (Dashboard → Pages)

Ops-Dashboard wird **nicht** als eigene Pages-Site deployed, sondern als **Site-Root** des Important-Links-Repos:

- Script: [`scripts/deploy_dawn_dashboard.sh`](../../scripts/deploy_dawn_dashboard.sh)
- Remote (Default): `git@github.com:mdimmers-webweit/lastwar-dawn-important-links.git`
- Öffentlich: `https://lastwar-dawn-important-links.pages.dev/`
- Lokaler Clone-Pfad: `../lastwar-dawn-important-links-deploy` (übersteuerbar per Env)

Ablauf kurz:

1. `export_dashboard_json.py` (Sheet → `dawn-dashboard/data/`; Soft-Fail bei Sheet-429)
2. Clone/Reset Deploy-Repo
3. Kopiert `index.html`, `app.js`, `styles.css`, `data/*`, ggf. `functions/api/config.js`
4. Sync `vsWeeks` in Root-`config.json`
5. Commit + Push → Cloudflare Pages

Source-of-truth für UI-Code: `~/lastwar/dawn-dashboard/` (+ API-Stück aus `dawn-important-links/`). Deploy-Repo ist Snapshot-Ziel.
