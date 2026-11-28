param(
    [ValidateSet('desktop', 'web', 'build', 'check')]
    [string]$Mode = 'desktop'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $project 'data/tools'
$desktopData = Join-Path $project 'data/desktop'
$webData = Join-Path $project 'data/web-dev'
$env:FABLE_DESKTOP_DATA_DIR = $desktopData
$env:FABLE_GEOMETRY_BUILD_PYTHON = Join-Path $tools 'TripoSR/.venv/Scripts/python.exe'
$env:FABLE_GEOMETRY_EMBEDDED = Join-Path $tools 'ComfyUI_windows_portable/python_embeded'

if ($Mode -eq 'check') {
    [pscustomobject]@{
        Project = $project
        DesktopWorkspace = $desktopData
        WebWorkspace = $webData
        Tools = $tools
        GeometryPython = $env:FABLE_GEOMETRY_BUILD_PYTHON
        EmbeddedPython = $env:FABLE_GEOMETRY_EMBEDDED
    } | ConvertTo-Json -Compress
    exit 0
}

if ($Mode -eq 'web') {
    Push-Location $project
    try {
        & (Get-Command python -ErrorAction Stop).Source -m fablespool.server --data $webData --background --open
        $result = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    exit $result
}

$buildDirectory = Join-Path $PSScriptRoot 'src-tauri/target/debug'
$application = Join-Path $buildDirectory 'fablespool-desktop.exe'
$engine = Join-Path $buildDirectory 'engine/fablespool-engine.exe'
if ($Mode -eq 'build' -or
    !(Test-Path -LiteralPath $application -PathType Leaf) -or
    !(Test-Path -LiteralPath $engine -PathType Leaf)) {
    if (!(Test-Path -LiteralPath $env:FABLE_GEOMETRY_BUILD_PYTHON -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $env:FABLE_GEOMETRY_EMBEDDED 'python313.zip') -PathType Leaf)) {
        throw 'The project needs its Python 3.13 geometry environment under data/tools.'
    }
    Push-Location $PSScriptRoot
    try {
        & (Get-Command npm.cmd -ErrorAction Stop).Source run build
        $result = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($result -ne 0 -or $Mode -eq 'build') { exit $result }
}
$process = Start-Process -FilePath $application -WorkingDirectory $buildDirectory -PassThru
$process.WaitForExit()
exit $process.ExitCode
