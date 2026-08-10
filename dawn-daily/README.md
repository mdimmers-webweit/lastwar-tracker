# DawN Daily

Alliance VS daily announcement generator.

- **Host:** Cloudflare Pages → https://lastwar-daily-anno.pages.dev
- **Config:** [`config.json`](config.json) in this repo
- **UI:** English — Build + Copy; Add Fixed (commits via GitHub) or Today only (`localStorage`)
- **Shiny list:** Pages Function `/api/shiny` proxies dracgon

## Cloudflare secrets

Settings → **Variables and Secrets**:

| Name | Type | Purpose |
|------|------|---------|
| `GITHUB_TOKEN` | Secret | Fine-grained PAT, Contents read/write on this repo |

After changing secrets, trigger a new deployment so Functions pick them up.

## Change fixed config

- In the UI: Add → **Fixed**, or
- Edit `config.json` and push to `main`

## Build settings

Framework preset: **None**. Build command empty. Output directory empty / `/`.
