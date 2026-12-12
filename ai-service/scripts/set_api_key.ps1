# Prompts for the LLM API key with masked input and saves it to ai-service/.env.
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root '.env'
if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath (Join-Path $root '.env.example') -Destination $envFile
}

$secure = Read-Host -Prompt 'Gemini API key (input is hidden)' -AsSecureString
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer).Trim()
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
}

if ($key -notmatch '^[A-Za-z0-9._-]{20,}$') {
    Write-Host 'This does not look like an API key. Nothing was saved.' -ForegroundColor Red
    exit 1
}

$lines = @([IO.File]::ReadAllLines($envFile) | Where-Object { $_ -notmatch '^\s*LLM_API_KEY\s*=' })
$lines += "LLM_API_KEY=$key"
# UTF-8 without BOM: a BOM would corrupt the first variable name.
[IO.File]::WriteAllLines($envFile, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))
Write-Host 'LLM_API_KEY saved to .env.' -ForegroundColor Green
