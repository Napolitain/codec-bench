[CmdletBinding()]
param([switch]$SkipSmoke)
$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitProcess -or [Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE') -ne 'AMD64') {
    throw 'The pinned Windows benchmark tools require x64 PowerShell.'
}
Push-Location $PSScriptRoot
try {
    if (-not (Get-Command scoop -ErrorAction SilentlyContinue)) {
        $installer = Join-Path ([IO.Path]::GetTempPath()) ("scoop-" + [Guid]::NewGuid() + ".ps1")
        try {
            Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/ScoopInstaller/Install/e983215f03f87e63e341337fe106fb5fc9c35bd1/install.ps1' -OutFile $installer
            if ((Get-FileHash $installer -Algorithm SHA256).Hash -ne '4d2e09ddc6deba5268dc8125f5234c16327cc3f39b104172e91fe3838ac9c639') {
                throw 'Scoop installer checksum mismatch.'
            }
            if ($env:GITHUB_ACTIONS -eq 'true') { & $installer -RunAsAdmin } else { & $installer }
        } finally { Remove-Item $installer -Force -ErrorAction SilentlyContinue }
    }
    foreach ($utility in 'git','uv','gh','prek') {
        if (-not (Get-Command $utility -ErrorAction SilentlyContinue)) {
            scoop install "main/$utility"
            if ($LASTEXITCODE) { throw "Could not install $utility." }
        }
    }
    $folder = New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot 'build/scoop')
    $pins = @{
        ffmpeg = '9cc37f573455314f7b05224839be6cd2080088b8'
        vmaf = '92ec0057b8267603a1ddd52548f4706ff14845de'
    }
    foreach ($name in $pins.Keys) {
        $manifest = Invoke-RestMethod "https://raw.githubusercontent.com/ScoopInstaller/Main/$($pins[$name])/bucket/$name.json"
        $app = "codec-bench-$name-$($manifest.version)"
        if ($name -eq 'ffmpeg') {
            $manifest.bin = @( @('bin\ffmpeg.exe','codec-bench-ffmpeg'), @('bin\ffprobe.exe','codec-bench-ffprobe') )
        } else { $manifest.bin = ,@('vmaf.exe','codec-bench-vmaf') }
        $manifestPath = Join-Path $folder.FullName "$app.json"
        $manifest | ConvertTo-Json -Depth 15 | Set-Content -Encoding UTF8 $manifestPath
        $installed = scoop list $app
        if (-not ($installed | Where-Object Name -eq $app)) {
            scoop install $manifestPath
            if ($LASTEXITCODE) { throw "Could not install $app." }
        }
    }
    uv sync --locked
    if ($LASTEXITCODE) { throw 'Python environment setup failed.' }
    if (-not $SkipSmoke) {
        uv run --locked codec-bench run --smoke
        if ($LASTEXITCODE) { throw 'Encoder smoke test failed.' }
    }
} finally { Pop-Location }
