$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Get-Command python -ErrorAction Stop
$target = Join-Path $PSScriptRoot 'src-tauri/engine-payload'
$work = Join-Path $PSScriptRoot '.build'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $work 'pyinstaller-cache'
$ui = Join-Path $work 'ui'
$importPage = Join-Path $ui 'history-import'
$workerFiles = Join-Path $work 'worker-files'
$workers = Join-Path $workerFiles 'workers'
New-Item -ItemType Directory -Path $work, $target, $ui, $importPage, $workers -Force | Out-Null
Copy-Item -Path (Join-Path $project 'fablespool/web/*') -Destination $ui -Recurse -Force
foreach ($file in @('app.js', 'style.css')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "ui/$file") -Destination $importPage -Force
}
foreach ($file in @('workbench-bridge.js', 'migration.js', 'workbench-desktop.js', 'workbench-desktop.css', 'repair-workbench.js', 'repair-workbench.css', 'window-chrome.js', 'window-chrome.css', 'desktop-settings.js', 'desktop-settings.css', 'desktop-preferences.js', 'app-mark.png')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "ui/$file") -Destination $ui -Force
}

function Get-SharedRegion($html, $name) {
    $pattern = '(?s)<!-- shared:' + $name + ' -->(.*?)<!-- /shared:' + $name + ' -->'
    $regions = [regex]::Matches($html, $pattern)
    if ($regions.Count -ne 1) { throw "Expected one HTML region named $name" }
    return $regions[0].Groups[1].Value.Trim()
}

$webHome = [IO.File]::ReadAllText((Join-Path $ui 'index.html'))
$webPrinting = [IO.File]::ReadAllText((Join-Path $ui 'extensions.html'))
$shell = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'ui/workbench.html'))
$importShell = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'ui/index.html'))
$importShell = $importShell.Replace('{{window}}', (Get-SharedRegion $shell 'window'))
[IO.File]::WriteAllText((Join-Path $importPage 'index.html'), $importShell)
$create = Get-SharedRegion $webHome 'create'
$create = [regex]::Replace($create, '(?s)<!-- shared:references -->.*?<!-- /shared:references -->', '')
$shell = $shell.Replace('{{create}}', $create).Replace('{{printing}}', (Get-SharedRegion $webPrinting 'printing'))
$settingsShell = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'ui/settings.html'))
foreach ($region in @('providers', 'localmodels', 'settingshistory')) {
    $settingsShell = $settingsShell.Replace("{{$region}}", (Get-SharedRegion $webHome $region))
}
$shell = $shell.Replace('{{settings}}', $settingsShell)
foreach ($region in @('workflow', 'environment')) {
    $shell = $shell.Replace("{{$region}}", (Get-SharedRegion $webHome $region))
}
if ($shell -match '\{\{[a-z]+\}\}') { throw 'The desktop workbench contains an unresolved HTML region.' }
[IO.File]::WriteAllText((Join-Path $ui 'index.html'), $shell)

# Keep these scripts away from the frozen engine's Python DLLs and extensions.
foreach ($file in @('__init__.py', 'api_errors.py', 'artifacts.py', 'jobs.py', 'progress.py', 'recipes.py', 'model_catalog.py', 'part_assets.py')) {
    Copy-Item -LiteralPath (Join-Path $project "fablespool/$file") -Destination $workerFiles -Force
}
foreach ($file in @('asset.py', 'blender.py', 'dimension.FCMacro', 'triposr.py', 'triposg.py', 'quality.py', 'print_repair.py', 'precision_checks.py', 'hunyuan.py')) {
    Copy-Item -LiteralPath (Join-Path $project "fablespool/workers/$file") -Destination $workers -Force
}
$comfyNodes = Join-Path $workers 'comfy_nodes/FableSpoolGeometry'
New-Item -ItemType Directory -Path $comfyNodes -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $project 'fablespool/workers/comfy_nodes/FableSpoolGeometry/__init__.py') -Destination $comfyNodes -Force

$geometryBuildPython = $env:FABLE_GEOMETRY_BUILD_PYTHON
if (!$geometryBuildPython) {
    $geometryBuildPython = Join-Path $project 'data/tools/TripoSR/.venv/Scripts/python.exe'
}
$geometryEmbedded = $env:FABLE_GEOMETRY_EMBEDDED
if (!$geometryEmbedded) {
    $geometryEmbedded = Join-Path $project 'data/tools/ComfyUI_windows_portable/python_embeded'
}
if (!(Test-Path -LiteralPath $geometryBuildPython) -or !(Test-Path -LiteralPath $geometryEmbedded)) {
    throw 'Configure FABLE_GEOMETRY_BUILD_PYTHON and FABLE_GEOMETRY_EMBEDDED. See desktop/README.md.'
}
$geometryRuntime = Join-Path $work ('geometry-runtime-' + [Guid]::NewGuid().ToString('N'))
& $geometryBuildPython -I (Join-Path $PSScriptRoot 'prepare-geometry.py') $geometryEmbedded $geometryRuntime (Join-Path $workers 'hunyuan.py')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$engineArgs = @('--paths', $project, '--add-data', "$workerFiles;worker-runtime/fablespool",
                '--add-data', "$geometryRuntime;geometry-runtime")
$sdk = Join-Path $project 'data/tools/cloud-sdk'
if (Test-Path -LiteralPath (Join-Path $sdk 'tencentcloud/ai3d')) { $engineArgs += @('--paths', $sdk) }
try {
    & $python.Source -m PyInstaller --noconfirm --onedir --name fablespool-engine @engineArgs --distpath $target --workpath $work --specpath $work (Join-Path $PSScriptRoot 'engine_entry.py')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    $buildRoot = (Resolve-Path -LiteralPath $work).Path.TrimEnd('\') + '\'
    $runtimeRoot = (Resolve-Path -LiteralPath $geometryRuntime).Path
    if ($runtimeRoot.StartsWith($buildRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $runtimeRoot -Recurse -Force
    }
}
