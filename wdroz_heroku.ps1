# Wdrożenie Poczty na Heroku jednym uruchomieniem (wymaga Heroku CLI: https://devcenter.heroku.com/articles/heroku-cli)
#   .\wdroz_heroku.ps1                # nowa aplikacja z losową nazwą
#   .\wdroz_heroku.ps1 moja-poczta    # nowa aplikacja o podanej nazwie albo aktualizacja istniejącej
param([string]$App = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# ustawienia z lokalne.env (adresy konta, imię) – ten plik nie trafia do repozytorium
$cfg = @{}
if (Test-Path lokalne.env) { Get-Content lokalne.env -Encoding UTF8 | Where-Object { $_ -match '^\s*[^#].*=' } | ForEach-Object { $k, $v = $_ -split '=', 2; $cfg[$k.Trim()] = $v.Trim() } }
if (-not $cfg["POCZTA_ALLOWED"]) { Write-Host "Uzupełnij POCZTA_ALLOWED w lokalne.env (adresy Twojego konta Microsoft)." -ForegroundColor Red; exit 1 }

if (-not (Get-Command heroku -ErrorAction SilentlyContinue)) {
    Write-Host "Brak Heroku CLI. Zainstaluj: https://devcenter.heroku.com/articles/heroku-cli i uruchom ponownie." -ForegroundColor Red
    exit 1
}
heroku auth:whoami *> $null
if ($LASTEXITCODE -ne 0) { heroku login }

$exists = $false
if ($App) { heroku apps:info -a $App *> $null; $exists = ($LASTEXITCODE -eq 0) }

if (-not $exists) {
    $created = if ($App) { heroku apps:create $App --json | ConvertFrom-Json } else { heroku apps:create --json | ConvertFrom-Json }
    $App = $created.name
    heroku buildpacks:add -a $App heroku/nodejs
    heroku buildpacks:add -a $App heroku/python
    $secret = -join ((1..48) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
    $vars = @("POCZTA_SECRET=$secret", "POCZTA_AI_MODEL=claude-haiku-5-5")
    foreach ($k in "POCZTA_ALLOWED", "POCZTA_USER_NAME", "POCZTA_AI_CONTEXT") { if ($cfg[$k]) { $vars += "$k=$($cfg[$k])" } }
    heroku config:set -a $App @vars
    Write-Host "Utworzono aplikację $App" -ForegroundColor Green
}

git push "https://git.heroku.com/$App.git" HEAD:main
if ($LASTEXITCODE -ne 0) { Write-Host "Wysyłka kodu nie powiodła się." -ForegroundColor Red; exit 1 }
heroku ps:scale web=1 -a $App
heroku open -a $App
Write-Host "Gotowe. Przy pierwszym wejściu strona pokaże, co ustawić w Azure (MS_CLIENT_ID, MS_CLIENT_SECRET)." -ForegroundColor Green
Write-Host "AI: heroku config:set -a $App CLAUDE_CODE_OAUTH_TOKEN=<token z claude setup-token>"
