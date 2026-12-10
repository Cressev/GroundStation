# Compile the native launcher with Windows .NET Framework; no downloads or pip installs.
$ErrorActionPreference = 'Stop'
$taskProject = Split-Path -Parent $PSScriptRoot
$taskCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $taskCompiler)) {
    $taskCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $taskCompiler)) { throw 'Windows .NET Framework C# compiler not found' }
$taskSource = Join-Path $PSScriptRoot 'GroundStationLauncher.cs'
$taskOutput = Join-Path $taskProject 'GroundStation.exe'
if (Test-Path -LiteralPath $taskOutput) {
    $taskBackup = Join-Path $taskProject ('saved_data\launcher_backups\' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
    New-Item -ItemType Directory -Path $taskBackup -Force | Out-Null
    Copy-Item -LiteralPath $taskOutput -Destination $taskBackup
}
& $taskCompiler /nologo /target:winexe /platform:anycpu /codepage:65001 /reference:System.Windows.Forms.dll "/out:$taskOutput" $taskSource
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
Get-FileHash -LiteralPath $taskOutput -Algorithm SHA256
