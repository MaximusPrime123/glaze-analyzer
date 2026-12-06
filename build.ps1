# Build a standalone Windows copy of the Ceramic Glaze Analyzer.
#
#   .\build.ps1
#
# Nothing in the source tree is modified: the app keeps running from source
# with `python main.py`, and this only writes build\ and dist\ (both ignored
# by git). Re-run it after changing code to refresh the copy.
#
# The packaged app is self-contained (Python, PySide6, numpy and scipy are
# bundled), so it runs on a machine without Python installed. It keeps its own
# data folder next to the exe (dist\GlazeAnalyzer\data\), which this script
# seeds with a copy of your current data\ so the first launch shows the real
# recipes. From then on the two databases are independent -- the packaged copy
# is a snapshot, not a second live app you edit.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "PyInstaller is not installed. Install it once with:" -ForegroundColor Yellow
    Write-Host "    python -m pip install --user pyinstaller"
    exit 1
}

# PyInstaller rebuilds dist\GlazeAnalyzer from scratch, and the packaged app
# keeps its database in dist\GlazeAnalyzer\data. Move that folder out of the
# way first so a rebuild never destroys data the packaged copy has collected.
$dataTarget = "dist\GlazeAnalyzer\data"
# Kept in the system temp folder, not inside dist\ or build\: PyInstaller owns
# both of those and may clear them, which is the whole thing this avoids.
$stash = Join-Path $env:TEMP "glaze-analyzer-package-data"
if (Test-Path $stash) {
    Remove-Item -Path $stash -Recurse -Force
}
if (Test-Path $dataTarget) {
    Move-Item -Path $dataTarget -Destination $stash -Force
}

Write-Host "Building dist\GlazeAnalyzer ..."
python -m PyInstaller --noconfirm --clean GlazeAnalyzer.spec
if ($LASTEXITCODE -ne 0) {
    Write-Host "Build failed -- see the PyInstaller output above." -ForegroundColor Red
    if (Test-Path $stash) { Move-Item -Path $stash -Destination $dataTarget -Force }
    exit $LASTEXITCODE
}

if (Test-Path $stash) {
    # A previous build's own data folder: put it back untouched.
    Move-Item -Path $stash -Destination $dataTarget -Force
    Write-Host "Kept the packaged app's existing data folder (dist\GlazeAnalyzer\data)."
}
elseif (Test-Path "data") {
    # First build: carry the current database, its backups and recipe photos
    # along, so the packaged app starts from the studio's real data.
    New-Item -ItemType Directory -Force -Path $dataTarget | Out-Null
    Copy-Item -Path "data\*" -Destination $dataTarget -Recurse -Force
    $builtCount = (Get-ChildItem $dataTarget | Measure-Object).Count
    Write-Host "Copied the current data\ folder beside the exe ($builtCount item(s))."
}

$exe = Resolve-Path "dist\GlazeAnalyzer\GlazeAnalyzer.exe"
Write-Host ""
Write-Host "Built: $exe" -ForegroundColor Green
Write-Host "Launch it, or copy the whole dist\GlazeAnalyzer folder anywhere you like."
