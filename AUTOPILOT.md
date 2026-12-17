# Detailz.xyz autopilot (detailz.xyz SEO + publish)

Everything below runs without manual steps. Monitor: [gatlabes01/stat Actions](https://github.com/gatlabes01/stat/actions).

## Primary loop (fastest)

1. **Cloudflare Worker** `detailz-publish-trigger` — every **15 minutes** at `:07, :22, :37, :52` → `publish-sequential` **only if** no sequential run is queued or in progress
2. **Publish news then trending (sequential)** — TMZ + Google Trends → git push `[CI Skip]`
3. **Deploy** — regenerates `sitemap-headlines.xml` + priority sitemaps → Cloudflare Pages
4. **Index pulse** — headline IndexNow waves + priority URLs (full-site blast on **index-surge**)

Backup: sequential cron at `:12, :27, :42, :57`. **Autopilot health check** every 15 min (`:10, :25, :40, :55`) — live URLs (retries), Worker `/ping` + `/status`, last real sequential run; **nudge** starts sequential or index-surge if stale; **recover** re-runs both after a failed check.

**Actions UI:** One **publish-sequential** run can stay yellow **~12–15 minutes**. That is normal. **Cancelled** standalone **Deploy Cloudflare Pages** means sequential or index-surge already deployed (same `deploy-pages` queue). Full-site IndexNow runs on **index-surge** every 3 min.

## Ranking signals (automatic)

| Signal | What |
|--------|------|
| `sitemap-headlines.xml` | ~200 strongest headline URLs (news + hot trending), priority 1.0 |
| `sitemap-priority.xml` | ~800 crawl-priority URLs |
| `news/news-sitemap.xml` | Google News titles (7-day window) |
| Index surge | Every 3 min: IndexNow + **deploy live** sitemaps |
| Deploy Pages | After sequential + index-surge (no standalone schedule) |
| Homepage | Internal links to latest headlines |
| Worker + feeds | PubSubHubbub on `/news/feed.xml` and `/trending/feed.xml` |

## Secrets (GitHub)

Required: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `INDEXNOW_KEY`, `WORKER_GITHUB_PAT`

Recommended for second-read rewrites: `OPENAI_API_KEY`

## Live checks

- https://detailz.xyz/sitemap-headlines.xml
- https://detailz.xyz/sitemap_index.xml
- Worker: `.../ping` → `has_pat: true`; `.../status` → `sequential_busy`
- Actions: **Autopilot health check** (hourly)