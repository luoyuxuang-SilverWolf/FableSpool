param(
    [ValidateSet('desktop', 'build', 'check')]
    [string]$Mode = 'desktop'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $project 'data/tools'
$desktopData = Join-Path $project 'data/desktop'
$env:FABLE_DESKTOP_DATA_DIR = $desktopData

if ($Mode -eq 'check') {
    [pscustomobject]@{
        Project = $project
        DesktopWorkspace = $desktopData
        Tools = $tools
        BuildPython = Join-Path $PSScriptRoot '.build/build-python/Scripts/python.exe'
        EmbeddedPython = Join-Path $PSScriptRoot '.build/python-3.13.14-embed-amd64'
    } | ConvertTo-Json -Compress
    exit 0
}

$buildDirectory = Join-Path $PSScriptRoot 'src-tauri/target/debug'
$application = Join-Path $buildDirectory 'fablespool-desktop.exe'
$engine = Join-Path $buildDirectory 'engine/fablespool-engine.exe'
if ($Mode -eq 'build' -or
    !(Test-Path -LiteralPath $application -PathType Leaf) -or
    !(Test-Path -LiteralPath $engine -PathType Leaf)) {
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
