# One-time Fly.io setup for SongBot (run from anywhere):
#   powershell -ExecutionPolicy Bypass -File songbot\scripts\fly_setup.ps1
# Optional params / env:
#   -BotToken <token>   (or env SONGBOT_TELEGRAM_TOKEN, or you'll be prompted)
#   -AdminIds "123,456" (or env SONGBOT_ADMIN_IDS; optional, for /stats)
#   -StandbyUrl "https://<songbot>.onrender.com" (optional, for failover)
#   -WebhookUrl "https://songbot-router.<sub>.workers.dev/webhook/<secret>" (optional, router)
#   -DryRun              show what would be done without touching Fly/GitHub
#
# Requires: flyctl (install: iwr https://fly.io/install.ps1 -useb | iex) and gh CLI.
param(
    [string]$BotToken = $env:SONGBOT_TELEGRAM_TOKEN,
    [string]$AdminIds = $env:SONGBOT_ADMIN_IDS,
    [string]$StandbyUrl = $env:SONGBOT_STANDBY_URL,
    [string]$WebhookUrl = $env:SONGBOT_WEBHOOK_URL,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$songbotDir = Split-Path -Parent $scriptDir
$repoRoot = Split-Path -Parent $songbotDir
$flyToml = Join-Path $songbotDir "fly.toml"
$toml = [System.IO.File]::ReadAllText($flyToml, [System.Text.Encoding]::UTF8)

$app = "melodycreate-bot"
if ($toml -match '(?m)^\s*app\s*=\s*"([^"]+)"') { $app = $Matches[1] }
$region = "fra"
if ($toml -match '(?m)^\s*primary_region\s*=\s*"([^"]+)"') { $region = $Matches[1] }

# --- read local .env (repo root); secrets never printed -----------------------
$envMap = @{}
$envPath = Join-Path $repoRoot ".env"
if (Test-Path $envPath) {
    foreach ($line in [System.IO.File]::ReadAllLines($envPath, [System.Text.Encoding]::UTF8)) {
        $t = $line.Trim()
        if (-not $t -or $t.StartsWith("#")) { continue }
        $i = $t.IndexOf("=")
        if ($i -lt 1) { continue }
        $k = $t.Substring(0, $i).Trim()
        $v = $t.Substring($i + 1).Trim()
        if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) {
            $v = $v.Substring(1, $v.Length - 2)
        }
        $envMap[$k] = $v
    }
}

if (-not $BotToken) {
    if ($DryRun) { $BotToken = "DRY_RUN_TOKEN" }
    else { $BotToken = Read-Host "Telegram token of @MelodyCreate_bot from @BotFather" }
}
if (-not $BotToken) { throw "Bot token is required." }

$secret = $envMap["SONGBOT_WEBHOOK_SECRET"]
if (-not $secret) {
    $secret = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
}

if (-not $AdminIds -and -not $DryRun) {
    $AdminIds = Read-Host "Your Telegram numeric ID for /stats (optional, press Enter to skip)"
}

$copyKeys = @(
    "GROQ_API_KEY", "GROQ_MODELS", "GEMINI_API_KEY", "GEMINI_MODELS",
    "MODEL_API_KEY", "MODEL_BASE_URL", "MODEL_NAME", "MODEL_FALLBACKS",
    "AIHUBMIX_API_KEY", "DASHSCOPE_API_KEY", "OPENROUTER_API_KEY",
    "SONGBOT_DAILY_LIMIT", "SUNO_COOKIE", "SUNO_COOKIES", "SUNO_MODEL",
    "TWOCAPTCHA_KEY", "HF_TOKEN"
)

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add("SONGBOT_TELEGRAM_TOKEN=$BotToken")
$lines.Add("SONGBOT_WEBHOOK_SECRET=$secret")
if ($AdminIds) { $lines.Add("SONGBOT_ADMIN_IDS=$AdminIds") }
if ($WebhookUrl) { $lines.Add("SONGBOT_WEBHOOK_URL=$WebhookUrl") }
foreach ($k in $copyKeys) {
    if ($envMap.ContainsKey($k) -and $envMap[$k]) { $lines.Add("$k=$($envMap[$k])") }
}

if ($DryRun) {
    Write-Host "[DRY RUN] app=$app region=$region"
    Write-Host "[DRY RUN] secrets to import (names only):"
    foreach ($l in $lines) {
        $name = $l.Substring(0, $l.IndexOf("="))
        Write-Host "  $name"
    }
    exit 0
}

# --- flyctl ------------------------------------------------------------------
$flyCmd = Get-Command flyctl -ErrorAction SilentlyContinue
if (-not $flyCmd) { $flyCmd = Get-Command fly -ErrorAction SilentlyContinue }
if (-not $flyCmd) {
    Write-Host "flyctl not found. Install it first:"
    Write-Host "  iwr https://fly.io/install.ps1 -useb | iex"
    Write-Host "then reopen the terminal and run this script again."
    exit 1
}
$fly = $flyCmd.Source

$who = (& $fly auth whoami 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) {
    Write-Host "Not logged in to Fly.io. Run 'fly auth signup' (or 'fly auth login'), then rerun."
    exit 1
}
Write-Host "Fly.io user: $who"

& $fly status -a $app *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Creating app $app ..."
    & $fly apps create $app
    if ($LASTEXITCODE -ne 0) { throw "fly apps create failed (is the name '$app' taken? change app in songbot/fly.toml)" }
}

$vols = (& $fly volumes list -a $app 2>&1 | Out-String)
if ($vols -notmatch "songbot_data") {
    Write-Host "Creating volume songbot_data ($region, 1 GB) ..."
    & $fly volumes create songbot_data -a $app -r $region -s 1 -y
    if ($LASTEXITCODE -ne 0) { throw "fly volumes create failed" }
}

$tmp = [System.IO.Path]::GetTempFileName()
try {
    [System.IO.File]::WriteAllLines($tmp, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Get-Content -LiteralPath $tmp -Encoding UTF8 | & $fly secrets import -a $app
    if ($LASTEXITCODE -ne 0) { throw "fly secrets import failed" }
} finally {
    Remove-Item -LiteralPath $tmp -ErrorAction SilentlyContinue
}
Write-Host "Secrets imported into Fly app '$app'."

# --- GitHub secrets/vars + deploy token (for auto-deploy workflow) -----------
$ghCmd = Get-Command gh -ErrorAction SilentlyContinue
if ($ghCmd) {
    & gh auth status *> $null
    if ($LASTEXITCODE -eq 0) {
        $tokOut = (& $fly tokens create deploy -a $app 2>$null)
        $deployToken = $tokOut | Where-Object { $_ -match '^FlyV1' } | Select-Object -First 1
        if (-not $deployToken) { $deployToken = $tokOut | Select-Object -Last 1 }
        if ($deployToken) {
            $deployToken = $deployToken.Trim()
            $deployToken | & gh secret set FLY_API_TOKEN | Out-Null
            Write-Host "GitHub secret FLY_API_TOKEN set."
        }
        $BotToken | & gh secret set SONGBOT_TELEGRAM_TOKEN | Out-Null
        $secret | & gh secret set SONGBOT_WEBHOOK_SECRET | Out-Null
        $primaryUrl = "https://$app.fly.dev"
        $primaryUrl | & gh variable set SONGBOT_PRIMARY_URL | Out-Null
        if ($StandbyUrl) { $StandbyUrl | & gh variable set SONGBOT_STANDBY_URL | Out-Null }
        if ($WebhookUrl) { $WebhookUrl | & gh variable set SONGBOT_WEBHOOK_URL | Out-Null }
        Write-Host "GitHub secrets/vars set: SONGBOT_TELEGRAM_TOKEN, SONGBOT_WEBHOOK_SECRET, FLY_API_TOKEN, SONGBOT_PRIMARY_URL"
    } else {
        Write-Host "gh CLI is not logged in - GitHub secrets not set (auto-deploy on push will be skipped)."
    }
} else {
    Write-Host "gh CLI not found - GitHub secrets not set (auto-deploy on push will be skipped)."
}

Write-Host ""
Write-Host "Done. Commit & push to main -> GitHub Actions deploys Fly automatically."
Write-Host "Or deploy right now:  cd songbot; $fly deploy --ha=false"
Write-Host "Health URL: https://$app.fly.dev/healthz"
