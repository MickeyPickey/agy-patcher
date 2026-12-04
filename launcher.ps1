# Installed Windows launcher. Prefer the latest release script when Python works.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$repo = if ($env:AGY_REPO) { $env:AGY_REPO } else { 'MickeyPickey/agy-patcher' }
$dir = $PSScriptRoot
$script = Join-Path $dir 'patcher.py'
$fallback = Join-Path $dir 'agy-patcher-fallback.exe'
$headers = @{ 'User-Agent' = 'agy-patcher' }
$python = $null
$pythonArgs = @()

try {
    $candidate = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    & $candidate.Source --version 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $python = $candidate.Source }
} catch {}
if (-not $python) {
    try {
        $candidate = Get-Command py.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
        & $candidate.Source -3 --version 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $python = $candidate.Source; $pythonArgs = @('-3') }
    } catch {}
}

$tag = $null
try {
    $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/latest" -Headers $headers -TimeoutSec 5
    if ($release.tag_name -match '^v\d+\.\d+\.\d+$') { $tag = $release.tag_name }
} catch {}

if ($python -and $tag) {
    $temp = Join-Path $dir ("patcher.{0}.tmp" -f [guid]::NewGuid().ToString('N'))
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/$repo/$tag/patcher.py" -OutFile $temp -TimeoutSec 15
        & $python @pythonArgs -c "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())" $temp
        if ($LASTEXITCODE -ne 0) { throw 'Downloaded script failed syntax validation.' }
        $version = & $python @pythonArgs $temp --version
        if ($LASTEXITCODE -ne 0 -or $version -notmatch ('\b' + [regex]::Escape($tag.TrimStart('v')) + '\b')) {
            throw 'Downloaded script version does not match the release.'
        }
        Move-Item -LiteralPath $temp -Destination $script -Force
    } catch {
        if (Test-Path -LiteralPath $script) { Write-Warning "Could not refresh the script; using the cached copy. $_" }
    } finally {
        Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
    }
}

# Keep an executable available for offline use and systems without Python.
if ($tag) {
    $installedVersion = ''
    if (Test-Path -LiteralPath $fallback) {
        try { $installedVersion = (& $fallback --version 2>$null | Out-String) } catch {}
    }
    if ($installedVersion -notmatch ('\b' + [regex]::Escape($tag.TrimStart('v')) + '\b')) {
        $tempExe = Join-Path $dir ("fallback.{0}.exe" -f [guid]::NewGuid().ToString('N'))
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$repo/releases/download/$tag/agy-patcher.exe" -OutFile $tempExe -TimeoutSec 60
            $version = & $tempExe --version
            if ($LASTEXITCODE -ne 0 -or $version -notmatch ('\b' + [regex]::Escape($tag.TrimStart('v')) + '\b')) {
                throw 'Downloaded executable version does not match the release.'
            }
            Move-Item -LiteralPath $tempExe -Destination $fallback -Force
        } catch {
            if (-not $python -and -not (Test-Path -LiteralPath $fallback)) { Write-Warning "Could not download executable: $_" }
        } finally {
            Remove-Item -LiteralPath $tempExe -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($python -and (Test-Path -LiteralPath $script)) {
    & $python @pythonArgs $script @args
    exit $LASTEXITCODE
}
if (Test-Path -LiteralPath $fallback) {
    & $fallback @args
    exit $LASTEXITCODE
}
Write-Error 'No usable Python script or fallback executable is available.'
exit 1
