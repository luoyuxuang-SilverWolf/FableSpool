param(
    [Parameter(Mandatory = $true)][string]$Notes,
    [string]$OutputDirectory = ''
)

$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'src-tauri/tauri.conf.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$version = $config.version
if ($version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'The stable update manifest requires a stable version.' }
$repo = 'luoyuxuang-SilverWolf/FableSpool'
$name = "FableSpool_${version}_x64-setup.exe"
$bundles = Join-Path $PSScriptRoot 'src-tauri/target/release/bundle/nsis'
$installer = Get-Item -LiteralPath (Join-Path $bundles $name)
$signature = Get-Item -LiteralPath (Join-Path $bundles "$name.sig")
if (!$OutputDirectory) { $OutputDirectory = Join-Path $PSScriptRoot ".build/releases/v$version" }
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$notesText = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $Notes).Path)
$manifest = @{
    version = $version
    notes = $notesText.Trim()
    pub_date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    size = $installer.Length
    platforms = @{
        'windows-x86_64' = @{
            signature = [System.IO.File]::ReadAllText($signature.FullName).Trim()
            url = "https://github.com/$repo/releases/download/v$version/$name"
        }
    }
}
if (!$manifest.platforms['windows-x86_64'].signature) { throw 'The updater signature is empty.' }
$utf8 = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $OutputDirectory 'latest.json'), ($manifest | ConvertTo-Json -Depth 6), $utf8)
$hash = (Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText((Join-Path $OutputDirectory 'SHA256SUMS.txt'), "$hash  $name`n", $utf8)
Copy-Item -LiteralPath $installer.FullName, $signature.FullName -Destination $OutputDirectory -Force
