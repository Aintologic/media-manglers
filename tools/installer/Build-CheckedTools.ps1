<#
.SYNOPSIS
    Check the build's own tools against the approved list, and install them when asked. Builds nothing.

.DESCRIPTION
    The approved list is build-tools.lock.json (with the Python embeddable package from components.lock.json): the
    exact version, official source and SHA-256 of every tool. Build-VideoManglerWorkbench.ps1 and
    Build-MediaManglersRelease.ps1 run this before they start any tool. It

     1  checks the pinned Python package with Windows' own SHA-256 and unpacks a fresh copy beside the build tools;
     2  runs checked_tools.py with that fresh copy, which checks every file an earlier build left and, with -Install,
        installs what is missing from checked files only (-Clean removes the installed tools first);
     3  removes the fresh copy.

    Anything changed, missing or not on the list stops here, with the file's name, before it has run.
    Returns one object: Ready, Message, Python (the checked environment's python.exe) and Folder.

.EXAMPLE
    tools\installer\Build-CheckedTools.ps1 -TestTools -Install -AllowToolDownloads
    Sets up the build tools and the test tools, without building the app.
#>
[CmdletBinding()]
param(
    [string]$BuildRoot = "",
    [ValidateSet("Python312", "Venv")] [string]$Route = "Python312",
    [ValidateSet("PyInstaller", "PySideDeploy")] [string]$Engine = "PyInstaller",
    [switch]$TestTools,
    [switch]$Clean,
    [switch]$Install,
    [switch]$AllowToolDownloads
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$ProgressPreference = "SilentlyContinue"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).ProviderPath
if ([string]::IsNullOrWhiteSpace($BuildRoot)) { $BuildRoot = Join-Path $repoRoot "AREA51\TEMP\workbench-build" }
$BuildRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildRoot)
$CacheRoot = Join-Path $BuildRoot "components"
. (Join-Path $PSScriptRoot "PinnedFiles.ps1")
Add-Type -AssemblyName System.IO.Compression.FileSystem

$parts = (Get-Content -LiteralPath (Join-Path $PSScriptRoot "components.lock.json") -Raw | ConvertFrom-Json).components
$folder = Join-Path $BuildRoot $(if ($Route -eq "Venv") { "venv" } else { "python-$($parts.python.version)-embed-amd64" })
$python = Join-Path $folder $(if ($Route -eq "Venv") { "Scripts\python.exe" } else { "python.exe" })
if (-not $AllowToolDownloads -and -not (Test-Path -LiteralPath (Join-Path $CacheRoot "python\$($parts.python.file)"))) {
    # Without the approved Python there is nothing to check with, so nothing that is there may be used.
    return [pscustomobject]@{ Ready = $false; Message = "The build tools cannot be checked: $($parts.python.file) has not been fetched yet."; Python = $python; Folder = $folder }
}
$pythonZip = Get-PinnedComponent $parts.python "python" -NoDownload:(-not $AllowToolDownloads)
$helperArguments = @((Join-Path $PSScriptRoot "checked_tools.py"), "--route", $Route, "--build-root", $BuildRoot, "--use", $Engine)
if ($TestTools) { $helperArguments += @("--use", "tests") }
if ($Clean) { $helperArguments += "--clean" }
if ($Install) { $helperArguments += "--install" }
if ($AllowToolDownloads) {
    $helperArguments += @("--download", "--truststore", (Get-PinnedComponent $parts.truststore "truststore"))
}

# Never a Python an earlier build left: a new folder, unpacked now from the file that was just checked.
$checker = Join-Path $BuildRoot ("checker-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$answer = $null
try {
    [System.IO.Compression.ZipFile]::ExtractToDirectory($pythonZip, $checker)
    & (Join-Path $checker "python.exe") -B @helperArguments | ForEach-Object {
        if ("$_".StartsWith('{"state"')) { $answer = "$_" | ConvertFrom-Json } else { Write-Host "  $_" }
    }
}
finally {
    if (Test-Path -LiteralPath $checker) {
        try { Invoke-FileStep -Path (Join-Path $checker "python.exe") -Step { [System.IO.Directory]::Delete($checker, $true) } }
        catch { Write-Warning "The temporary folder $checker could not be removed; it is never used again. $($_.Exception.Message)" }
    }
}
if (-not $answer) { throw "BUILD STOPPED: the check of the build tools did not finish (see above). Nothing was run or installed." }
if ($answer.state -eq "refused") { throw "BUILD STOPPED: $($answer.message)" }
$ready = $answer.state -eq "ready"
if ($ready) { Write-Host "Build tools checked: $($answer.message)." -ForegroundColor Green }
[pscustomobject]@{ Ready = $ready; Message = $answer.message; Python = $python; Folder = $folder }
