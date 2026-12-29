param([switch]$Test, [switch]$Run)
$ErrorActionPreference = 'Stop'
$msbuild = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\MSBuild.exe'
$pack = Join-Path $PSScriptRoot '.packages\net48'
if (-not (Test-Path (Join-Path ${env:ProgramFiles(x86)} 'Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8\PresentationFramework.dll')) -and
    -not (Test-Path "$pack\build\.NETFramework\v4.8\RedistList\FrameworkList.xml")) {
    New-Item -ItemType Directory -Force (Split-Path $pack) | Out-Null
    $uri = 'https://api.nuget.org/v3-flatcontainer/microsoft.netframework.referenceassemblies.net48/1.0.3/microsoft.netframework.referenceassemblies.net48.1.0.3.nupkg'
    Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile "$pack.zip"
    if ((Get-FileHash "$pack.zip").Hash -ne '8A7E348538E7EB91351696911689F49E3D4F63F8BAB517432BBE159B8B1104A2') {
        throw 'Unexpected .NET Framework reference package checksum.'
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory("$pack.zip", $pack)
}
& $msbuild "$PSScriptRoot\AIStudyAssistant.sln" /nologo /verbosity:minimal /p:Configuration=Release /p:Platform=x64
if ($LASTEXITCODE) { throw 'Desktop build failed.' }
if ($Test -or $Run) {
    if (-not $env:AISTUDY_PYTHON) { $env:AISTUDY_PYTHON = (Get-Command python.exe).Source }
    if ($Test) {
        & "$PSScriptRoot\tests\bin\Release\AIStudyAssistant.Tests.exe"
        if ($LASTEXITCODE) { throw 'Desktop tests failed.' }
    }
    if ($Run) { & "$PSScriptRoot\App\bin\Release\AIStudyAssistant.exe" }
}
