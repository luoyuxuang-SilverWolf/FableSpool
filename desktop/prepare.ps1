param(
    [switch]$ReuseGeometry
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$npm = Get-Command npm.cmd -ErrorAction Stop
$target = Join-Path $PSScriptRoot 'src-tauri/engine-payload'
$work = Join-Path $PSScriptRoot '.build'
$python = $env:FABLE_GEOMETRY_BUILD_PYTHON
if (!$python) {
    $python = Join-Path $work 'build-python/Scripts/python.exe'
}
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run desktop/bootstrap-build.ps1 using a Windows x64 Python 3.13 installation.'
}
$env:PYINSTALLER_CONFIG_DIR = Join-Path $work 'pyinstaller-cache'
$frontend = Join-Path $PSScriptRoot 'frontend'
$workerFiles = Join-Path $work 'worker-files'
$workers = Join-Path $workerFiles 'workers'
$buildTmp = Join-Path $work 'tmp'
New-Item -ItemType Directory -Path $work, $target, $workers, $buildTmp -Force | Out-Null
$env:TEMP = $buildTmp
$env:TMP = $buildTmp

# 1. Build modern React/Vite desktop frontend
Push-Location $frontend
try {
    if (!(Test-Path -LiteralPath (Join-Path $frontend 'node_modules') -PathType Container)) {
        & $npm.Source ci
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & $npm.Source run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}

# 2. Keep worker scripts away from the frozen engine's Python DLLs and extensions.
foreach ($file in @('__init__.py', 'api_errors.py', 'artifacts.py', 'cloud_models.py', 'cloud_run.py', 'jobs.py', 'progress.py', 'queue_runner.py', 'recipes.py', 'model_catalog.py', 'part_assets.py', 'support_diagnostics.py')) {
    Copy-Item -LiteralPath (Join-Path $project "fablespool/$file") -Destination $workerFiles -Force
}
foreach ($file in @('asset.py', 'blender.py', 'dimension.FCMacro', 'triposr.py', 'triposg.py', 'quality.py', 'mesh_repair.py', 'print_repair.py', 'precision_checks.py', 'hunyuan.py')) {
    Copy-Item -LiteralPath (Join-Path $project "fablespool/workers/$file") -Destination $workers -Force
}
$comfyNodes = Join-Path $workers 'comfy_nodes/FableSpoolGeometry'
New-Item -ItemType Directory -Path $comfyNodes -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $project 'fablespool/workers/comfy_nodes/FableSpoolGeometry/__init__.py') -Destination $comfyNodes -Force

# 3. Stage CPU geometry runtime and freeze Python engine via PyInstaller
$geometryEmbedded = $env:FABLE_GEOMETRY_EMBEDDED
if (!$geometryEmbedded) {
    $geometryEmbedded = Join-Path $work 'python-3.13.14-embed-amd64'
}
$geometryRuntime = Join-Path $work ('geometry-runtime-' + [Guid]::NewGuid().ToString('N'))
$existingGeometry = Join-Path $target 'fablespool-engine/geometry-runtime'
if ($ReuseGeometry -and (Test-Path -LiteralPath (Join-Path $existingGeometry 'python.exe') -PathType Leaf)) {
    Copy-Item -LiteralPath $existingGeometry -Destination $geometryRuntime -Recurse -Force
} else {
    & $python -I (Join-Path $PSScriptRoot 'prepare-geometry.py') $geometryEmbedded $geometryRuntime (Join-Path $workers 'hunyuan.py')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$engineArgs = @('--paths', $project, '--add-data', "$workerFiles;worker-runtime/fablespool",
                '--add-data', "$geometryRuntime;geometry-runtime")
try {
    & $python -m PyInstaller --noconfirm --onedir --name fablespool-engine @engineArgs --distpath $target --workpath $work --specpath $work (Join-Path $PSScriptRoot 'engine_entry.py')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $notices = Join-Path $target 'fablespool-engine/licenses'
    New-Item -ItemType Directory -Path $notices -Force | Out-Null
    foreach ($file in @('LICENSE', 'THIRD_PARTY_NOTICES.md')) {
        Copy-Item -LiteralPath (Join-Path $project $file) -Destination $notices -Force
    }
    foreach ($dependency in @('@tanstack/react-query', '@tanstack/query-core', 'clsx', 'fflate', 'lucide-react',
                               'react', 'react-dom', 'scheduler', 'three', 'zustand')) {
        $source = Join-Path $frontend "node_modules/$dependency"
        Get-ChildItem -LiteralPath $source -File | Where-Object { $_.Name -match '^(LICENSE|COPYING)(\.|$)' } |
            ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $notices (($dependency -replace '[^a-zA-Z0-9-]', '_') + '-' + $_.Name)) -Force }
    }
} finally {
    $buildRoot = (Resolve-Path -LiteralPath $work).Path.TrimEnd('\') + '\'
    $runtimeRoot = (Resolve-Path -LiteralPath $geometryRuntime).Path
    if ($runtimeRoot.StartsWith($buildRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $runtimeRoot -Recurse -Force
    }
}
