$ErrorActionPreference = "Stop"
$stat = "C:\Users\PC\Documents\GitHub\stat"
$env:REPO_ROOT = $stat
$env:EXPORT_DIR = $stat
$env:SITE_URL = "https://detailz.xyz"
$env:CLOUDFLARE_PAGES_PROJECT = "stat"
Set-Location "$stat\publisher"

Write-Host "=== resurface_site_seo (trending + news + indexnow + git) ===" -ForegroundColor Cyan
python tools/resurface_site_seo.py --news --indexnow --deploy github
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== reenrich_news (batch 40, rounds 20) ===" -ForegroundColor Cyan
python tools/reenrich_news.py --batch 40 --rounds 20 --deploy github
exit $LASTEXITCODE