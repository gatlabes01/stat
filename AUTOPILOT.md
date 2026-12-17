# Detailz.xyz autopilot (detailz.xyz SEO + publish)

Everything below runs without manual steps. Monitor: [gatlabes01/stat Actions](https://github.com/gatlabes01/stat/actions).

## Primary loop (fastest)

1. **Cloudflare Worker** `detailz-publish-trigger` — every **3 minutes** → `publish-sequential` (queued, never cancelled mid-run)
2. **Publish news then trending (sequential)** — TMZ + Google Trends → git push `[CI Skip]`
3. **Deploy** — regenerates `sitemap-headlines.xml` + priority sitemaps → Cloudflare Pages
4. **Index pulse** — headline IndexNow (3×) → priority → ~8.5k URL full-site blast + RSS hubs

Backup: sequential cron every 5 min at `:01, :06, …`

**Actions UI:** One **publish-sequential** run can stay yellow **12–20 minutes** (huge repo: news ~2 min, trending ~6 min, deploy ~2 min, index ~2 min). That is normal. Old grey **cancelled** rows are from the 1-minute Worker era. Full-site IndexNow runs on **index-surge** every 3 min, not on every sequential run.

## Ranking signals (automatic)

| Signal | What |
|--------|------|
| `sitemap-headlines.xml` | ~200 strongest headline URLs (news + hot trending), priority 1.0 |
| `sitemap-priority.xml` | ~800 crawl-priority URLs |
| `news/news-sitemap.xml` | Google News titles (7-day window) |
| Index surge | Every 3 min: IndexNow + **deploy live** sitemaps |
| Deploy Pages | Every :05/:20/:35/:50 + after every publish |
| Homepage | Internal links to latest headlines |
| Worker + feeds | PubSubHubbub on `/news/feed.xml` and `/trending/feed.xml` |

## Secrets (GitHub)

Required: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `INDEXNOW_KEY`, `WORKER_GITHUB_PAT`

Recommended for second-read rewrites: `OPENAI_API_KEY`

## Live checks

- https://detailz.xyz/sitemap-headlines.xml
- https://detailz.xyz/sitemap_index.xml
- Worker: `https://detailz-publish-trigger.anastasiyazhugn3d.workers.dev/ping` → `has_pat: true`