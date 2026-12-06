param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$work = Join-Path $PSScriptRoot '.build'
New-Item -ItemType Directory -Path $work -Force | Out-Null
$venv = Join-Path $work 'build-python'
$buildPython = Join-Path $venv 'Scripts/python.exe'
& $Python -c "import sys, struct; sys.exit(0 if sys.version_info[:2] == (3, 13) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Windows x64 Python 3.13 is required.' }
if (!(Test-Path -LiteralPath $buildPython -PathType Leaf)) {
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Windows build environment.' }
}
& $buildPython -m pip install -r (Join-Path $PSScriptRoot 'requirements-build.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the pinned Windows build dependencies.' }

$name = 'python-3.13.14-embed-amd64'
$zip = Join-Path $work "$name.zip"
$embedded = Join-Path $work $name
$expected = '90b4e5b9898b72d744650524bff92377c367f44bd5fbd09e3148656c080ad907'
if (!(Test-Path -LiteralPath $zip -PathType Leaf)) {
    $part = "$zip.part"
    Invoke-WebRequest -UseBasicParsing 'https://www.python.org/ftp/python/3.13.14/python-3.13.14-embed-amd64.zip' -OutFile $part
    if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $expected) {
        throw 'Python embeddable ZIP SHA-256 does not match python.org.'
    }
    Move-Item -LiteralPath $part -Destination $zip
}
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) {
    throw "Cached Python ZIP failed SHA-256 validation. Remove $zip and retry."
}
Expand-Archive -LiteralPath $zip -DestinationPath $embedded -Force
