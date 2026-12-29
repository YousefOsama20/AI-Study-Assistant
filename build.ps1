# Run from Windows PowerShell after activating the Agent Conda environment.
[CmdletBinding()]
param([switch]$PostgresTests)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-BuildPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Python step failed ($LASTEXITCODE): $($args -join ' ')" }
}

$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$msbuild = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\MSBuild.exe"
$release = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full').Release
if (-not [Environment]::Is64BitOperatingSystem -or $release -lt 528040 -or -not (Test-Path $msbuild)) {
    throw 'Windows x64, .NET Framework 4.8 or newer and MSBuild are required.'
}
$priorPython = $env:AISTUDY_PYTHON
$priorTests = $env:RUN_IMPORT_DB_TESTS
$priorProfile = $env:AISTUDY_PROFILE
Push-Location $PSScriptRoot
try {
    $env:AISTUDY_PYTHON = $python
    $env:AISTUDY_PROFILE = 'postgres'
    $env:RUN_IMPORT_DB_TESTS = if ($PostgresTests) { '1' } else { '0' }
    Invoke-BuildPython -c "import sys,struct,sqlite3; assert sys.version_info[:2]==(3,10) and struct.calcsize('P')==8,'Activate Python 3.10 x64 (Agent)'; sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE probe USING fts5(body)'); print(sys.executable)"
    Invoke-BuildPython -m pip install --disable-pip-version-check -q -r src/requirements-build.txt
    Invoke-BuildPython -m pip check
    Invoke-BuildPython packaging/release.py --verify-runtime

    $tools = Join-Path $PSScriptRoot '.build\tools'
    New-Item -ItemType Directory -Path $tools -Force | Out-Null
    $archive = Join-Path $tools 'nsis.zip'
    $expected = 'C7D27F780DDB6CFFB4730138CD1591E841F4B7EDB155856901CDF5F214394FA1'
    if (-not (Test-Path -LiteralPath $archive)) {
        $uri = 'https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip'
        Invoke-WebRequest -Uri $uri -UseBasicParsing -OutFile $archive
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $expected) {
        throw "Check the NSIS 3.11 archive. Unexpected SHA256 in $archive"
    }
    if (-not (Test-Path (Join-Path $tools 'nsis-3.11\makensis.exe'))) {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($archive, $tools)
    }

    Push-Location src
    try {
        Invoke-BuildPython -m pytest -q tests --tb=short
    } finally { Pop-Location }
    & "$PSScriptRoot\desktop\build.ps1" -Test
    Invoke-BuildPython packaging/release.py
} finally {
    $env:AISTUDY_PYTHON = $priorPython
    $env:RUN_IMPORT_DB_TESTS = $priorTests
    $env:AISTUDY_PROFILE = $priorProfile
    Pop-Location
}
