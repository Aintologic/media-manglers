<#
.SYNOPSIS
    Build both Windows editions of Media Manglers from one packaged application folder (installer plan, Stage 6):
    the portable ZIP and the per-user installer, with the checksums written last.

.DESCRIPTION
    Run on the build PC from the repository (Windows PowerShell 5.1 or PowerShell 7):

        tools\installer\Build-MediaManglersRelease.ps1 -InnoSetupDir <folder> -ValidationLabel <label>

     1  Checks: the tree is CLEAN (or -AllowDirty, recorded as DIRTY); the pinned Inno Setup 7.1.1
        (build-tools.lock.json) matches file by file; TMP and TEMP point into the build's own output folder
        (by default AREA51\TEMP\installer-build\out\<version>-<commit>-<time>\tmp).
     2  Builds the Workbench with tools\gui\Build-VideoManglerWorkbench.ps1 (-SmokeTest), which also fetches and checks
        every pinned part of the runtime folder (components.lock.json). -SkipWorkbenchBuild reuses dist\ when it was
        built from this very commit.
     3  Assembles the ONE packaged application folder (stage\VideoManglerWorkbench). -TestVersion stamps a test build
        with another version number, same code (VERSION and the two build identity files).
     4  SIGNING STEP A (switched off): our own programs in that folder.
     5  The build-only file list: the SHA-256 of every file in the folder. Never shipped.
     6  The privacy check (generic rules, and the private rules when this PC has them) over the folder in ZIP contents
        mode, and over the installer script as it is compiled.
     7  The portable ZIP from that folder, checked member by member, then privacy-checked in ZIP contents mode.
     8  The installer from that folder with the pinned Inno Setup (SIGNING STEP B switched off), and Inno's own
        compile manifest matched against the build-only list: the installer holds exactly the scanned files.
     9  The exact release files copied into upload\: the installer, the portable ZIP, the mirrored FFmpeg ZIP and,
        when given (-FfmpegSourceParts), the FFmpeg source bundle.
    10  LAST: SHA256SUMS.txt from upload\, every file read again and confirmed.
    11  Prints the version, commit, CLEAN or DIRTY, and the SHA-256 and size of both editions and of the program.

    A build that is not for public release (a FFmpeg publish blocker in components.lock.json, a DIRTY tree, a
    -TestVersion, or -TestOnly for a clean build meant only for testing) says "Test build - not for public release"
    in the installer's title and in both file names.
    Nothing here publishes anything.
#>
[CmdletBinding()]
param(
    [string]$InnoSetupDir = "",
    [string]$ValidationLabel = "release-build",
    [string]$TestVersion = "",
    [switch]$TestOnly,
    [switch]$SkipWorkbenchBuild,
    [switch]$AllowDirty,
    [string]$FfmpegSourceParts = "",
    [switch]$Sign,
    [string]$OutRoot = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$ProgressPreference = "SilentlyContinue"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).ProviderPath
$buildRoot = Join-Path $repoRoot "AREA51\TEMP\installer-build"
if ([string]::IsNullOrWhiteSpace($InnoSetupDir)) { $InnoSetupDir = Join-Path $buildRoot "tools\innosetup-7.1.1" }
# Full paths from here on: Inno Setup reads a relative path against the script's own folder, not this one.
function Get-FullPath([string]$Path) { return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path) }
$InnoSetupDir = Get-FullPath $InnoSetupDir
if ($OutRoot) { $OutRoot = Get-FullPath $OutRoot }
if ($FfmpegSourceParts) { $FfmpegSourceParts = Get-FullPath $FfmpegSourceParts }
$buildPython = Join-Path $repoRoot "AREA51\TEMP\workbench-build\python-3.12.10-embed-amd64\python.exe"
$releaseFiles = Join-Path $PSScriptRoot "release_files.py"
$privacyCheck = Join-Path $repoRoot "tools\privacy\privacy_check.py"
$iss = Join-Path $PSScriptRoot "MediaManglers.iss"
$dist = Join-Path $repoRoot "dist\VideoManglerWorkbench"

function Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }
function Get-Sha256([string]$Path) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Invoke-Python {
    param([Parameter(ValueFromRemainingArguments)] [string[]]$Arguments)
    $answer = & $buildPython -I @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path -Leaf $Arguments[0]) $($Arguments[1]) failed (exit $LASTEXITCODE): $answer" }
    return ($answer | Select-Object -Last 1)
}
function Invoke-SigningStep([string]$Which, [string]$What) {
    # Installer plan 3.8: the two signing steps are in place and switched off until a signing certificate exists.
    if (-not $Sign) { Write-Host "  SIGNING STEP ${Which}: switched off ($What stays unsigned)."; return }
    throw "SIGNING STEP $Which is switched off: there is no signing certificate yet (installer plan, section 3.8). Build without -Sign."
}

# 1. Checks ---------------------------------------------------------------------------------------------------------
Step "1. Checks"
if (-not (Test-Path -LiteralPath $buildPython -PathType Leaf)) { throw "The build's Python 3.12.10 is missing ($buildPython). Build the Workbench once first (tools\gui\README.md)." }
$commit = (& git -C $repoRoot rev-parse HEAD).Trim().ToLowerInvariant()
$short = $commit.Substring(0, 7)
$dirty = @(& git -C $repoRoot status --porcelain=v1 --untracked-files=normal).Count -gt 0
$state = if ($dirty) { "DIRTY" } else { "CLEAN" }
if ($dirty -and -not $AllowDirty) { throw "The tree is DIRTY (git status lists changes). Commit or remove them, or pass -AllowDirty for a test build." }
Write-Host "  commit $commit ($state)"
$toolsLock = (Get-Content -LiteralPath (Join-Path $PSScriptRoot "build-tools.lock.json") -Raw | ConvertFrom-Json).tools.inno_setup
foreach ($pin in $toolsLock.files_sha256.PSObject.Properties) {
    $file = Join-Path $InnoSetupDir $pin.Name
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Inno Setup $($toolsLock.version) is not in $InnoSetupDir ($($pin.Name) is missing). $($toolsLock.how_to_obtain)" }
    if ((Get-Sha256 $file) -ne $pin.Value) { throw "$($pin.Name) in $InnoSetupDir does not match the pinned Inno Setup $($toolsLock.version)." }
}
$iscc = Join-Path $InnoSetupDir "ISCC.exe"
Write-Host "  Inno Setup $($toolsLock.version): every pinned file matches"
$components = (Get-Content -LiteralPath (Join-Path $PSScriptRoot "components.lock.json") -Raw | ConvertFrom-Json).components
$semantic = ([System.IO.File]::ReadAllText((Join-Path $repoRoot "VERSION"))).Trim()
$version = if ($TestVersion) { $TestVersion.Trim().TrimStart("v") } else { $semantic }
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "The version must be three numbers, like 0.12.0 (got '$version')." }
if ($TestVersion -and $version -eq $semantic) { throw "-TestVersion must differ from VERSION ($semantic)." }
$fileVersion = "$version.0"
$notForRelease = @()
$notForRelease += @($components.ffmpeg.publish_blockers | Where-Object { $_ })
if ($dirty) { $notForRelease += "The tree is DIRTY." }
if ($TestVersion) { $notForRelease += "A test build stamped as v$version (VERSION says $semantic)." }
if ($TestOnly) { $notForRelease += "Built for testing only (-TestOnly)." }
$testBuild = $notForRelease.Count -gt 0
$note = if ($testBuild) { "-Test-build-not-for-public-release" } else { "" }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if ([string]::IsNullOrWhiteSpace($OutRoot)) { $OutRoot = Join-Path $buildRoot "out" }
$out = Join-Path $OutRoot "v$version-$short-$stamp"
$stageRoot = Join-Path $out "stage"
$stage = Join-Path $stageRoot "VideoManglerWorkbench"
$upload = Join-Path $out "upload"
New-Item -ItemType Directory -Force -Path $stageRoot, $upload, (Join-Path $out "installer"), (Join-Path $out "portable") | Out-Null
# Every program the build starts keeps its temporary files in the build's own folder, never in the system's.
$oldTmp, $oldTemp = $env:TMP, $env:TEMP
$tmp = Join-Path $out "tmp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$env:TMP = $tmp
$env:TEMP = $tmp
$zipName = "MediaManglers-v$version-portable-windows-x64$note.zip"
$setupBase = "MediaManglers-Setup-v$version-windows-x64$note"
foreach ($reason in $notForRelease) { Write-Warning "NOT FOR RELEASE: $reason" }

try {
    # 2. The Workbench, with its pinned runtime --------------------------------------------------------------------
    Step "2. The Workbench and its pinned runtime"
    if ($SkipWorkbenchBuild) {
        $identity = Get-Content -LiteralPath (Join-Path $dist "BUILD_IDENTITY.json") -Raw | ConvertFrom-Json
        if ($identity.full_git_commit -ne $commit -or [bool]$identity.dirty -ne $dirty) {
            throw "dist\VideoManglerWorkbench was built from $($identity.full_git_commit) (dirty: $($identity.dirty)), not from $commit ($state). Build it again."
        }
        # The steps below run the build's Python, and no build has just checked it.
        $tools = & (Join-Path $PSScriptRoot "Build-CheckedTools.ps1")
        if (-not $tools.Ready) { throw $tools.Message }
        Write-Host "  reusing dist\VideoManglerWorkbench, built from this commit ($state)"
    } else {
        & (Join-Path $repoRoot "tools\gui\Build-VideoManglerWorkbench.ps1") -Engine PyInstaller -UsePython312BuildRuntime -SmokeTest -ValidationLabel $ValidationLabel
    }
    foreach ($needed in @("VideoManglerWorkbench.exe", "runtime\python\python.exe", "runtime\python\pythonw.exe", "runtime\ffmpeg\bin\ffmpeg.exe", "runtime\ffmpeg\bin\ffprobe.exe")) {
        if (-not (Test-Path -LiteralPath (Join-Path $dist $needed) -PathType Leaf)) { throw "The packaged folder has no $needed." }
    }

    # 3. The one packaged application folder ------------------------------------------------------------------------
    Step "3. The packaged application folder"
    & robocopy $dist $stage /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying the packaged folder failed (robocopy $LASTEXITCODE)." }
    if ($TestVersion) {
        # Same code, another version number: only the version the app and Setup show changes.
        [System.IO.File]::WriteAllText((Join-Path $stage "VERSION"), "$version`n", [System.Text.UTF8Encoding]::new($false))
        foreach ($identityFile in @("BUILD_IDENTITY.json", "_internal\media_manglers_workbench\workbench-build-identity.json")) {
            $path = Join-Path $stage $identityFile
            $identity = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
            $identity.semantic_version = $version
            $identity.file_version = $fileVersion
            $identity.product_version = $fileVersion
            $identity.validation_label = $ValidationLabel
            $identity | Add-Member -NotePropertyName "stamped_test_version_of" -NotePropertyValue $semantic -Force
            [System.IO.File]::WriteAllText($path, ($identity | ConvertTo-Json -Depth 5), [System.Text.UTF8Encoding]::new($false))
        }
        Write-Host "  stamped as v$version (same code as v$semantic, commit $short)"
    }
    $exe = Join-Path $stage "VideoManglerWorkbench.exe"
    if ((Get-Sha256 $exe) -ne (Get-Sha256 (Join-Path $dist "VideoManglerWorkbench.exe"))) { throw "The program in the packaged folder differs from the build's." }

    # 4. Signing step A ---------------------------------------------------------------------------------------------
    Step "4. Signing step A"
    Invoke-SigningStep "A" "VideoManglerWorkbench.exe and Video Mangler.ps1"

    # 5. The build-only file list -------------------------------------------------------------------------------------
    Step "5. The build-only file list"
    $fileList = Join-Path $out "build-file-list.json"
    Write-Host ("  " + (Invoke-Python $releaseFiles file-list --folder $stage --out $fileList))

    # 6. Privacy check of the folder and the installer script -------------------------------------------------------
    Step "6. Privacy check: the packaged folder and the installer script"
    $privateFile = if ($env:MEDIA_MANGLERS_PRIVACY_CONFIG) { $env:MEDIA_MANGLERS_PRIVACY_CONFIG } else { Join-Path $env:USERPROFILE ".config\media-manglers\privacy-private.json" }
    $privacyArgs = @()
    if (Test-Path -LiteralPath $privateFile -PathType Leaf) { $privacyArgs = @("--private"); Write-Host "  generic and private rules" }
    else { Write-Warning "The private privacy rules are not on this PC: generic rules only. Run the pre-publish check on the maintainer's PC before publishing." }
    & $buildPython -I $privacyCheck @privacyArgs paths --zip-contents $stage
    if ($LASTEXITCODE -ne 0) { throw "The privacy check found something in the packaged folder (see above)." }
    # The script as compiled, with the build PC's own folders replaced by the names they have inside Setup.
    $preprocessed = Join-Path $out "MediaManglers.preprocessed.iss"
    $scanDefines = @("/DAppVersion=$version", "/DFileVersion=$fileVersion", "/DStageDir=VideoManglerWorkbench", "/DOutputDir=installer",
        "/DOutputBaseName=$setupBase", "/DIconFile=Video Mangler.ico", "/DTestBuild=$([int]$testBuild)")
    $text = & $iscc --preprocess @scanDefines $iss
    if ($LASTEXITCODE -ne 0) { throw "The installer script could not be preprocessed." }
    [System.IO.File]::WriteAllLines($preprocessed, [string[]]$text, [System.Text.UTF8Encoding]::new($false))
    & $buildPython -I $privacyCheck @privacyArgs paths --scope repo $preprocessed
    if ($LASTEXITCODE -ne 0) { throw "The privacy check found something in the installer script (see above)." }

    # 7. The portable ZIP ---------------------------------------------------------------------------------------------
    Step "7. The portable ZIP"
    $zip = Join-Path $out "portable\$zipName"
    Write-Host ("  " + (Invoke-Python $releaseFiles zip --folder $stage --top "Media Manglers v$version" --list $fileList --out $zip))
    & $buildPython -I $privacyCheck @privacyArgs paths --zip-contents $zip
    if ($LASTEXITCODE -ne 0) { throw "The privacy check found something in the portable ZIP (see above)." }

    # 8. The installer ---------------------------------------------------------------------------------------------------
    Step "8. The installer"
    Invoke-SigningStep "B" "Setup and its uninstaller"
    $defines = @("/DAppVersion=$version", "/DFileVersion=$fileVersion", "/DStageDir=$stage", "/DOutputDir=$(Join-Path $out 'installer')",
        "/DOutputBaseName=$setupBase", "/DIconFile=$(Join-Path $repoRoot 'assets\Video Mangler.ico')", "/DTestBuild=$([int]$testBuild)")
    $compileTime = [System.Diagnostics.Stopwatch]::StartNew()
    & $iscc /Q @defines $iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup could not compile the installer (exit $LASTEXITCODE)." }
    Write-Host ("  compiled in {0:N0} s" -f $compileTime.Elapsed.TotalSeconds)
    $setup = Join-Path $out "installer\$setupBase.exe"
    $manifest = Join-Path $out "installer\$setupBase.manifest.txt"
    $match = Invoke-Python $releaseFiles manifest --manifest $manifest --stage $stage --list $fileList
    Write-Host "  installer contents against the build-only list: $match"

    # 9. The exact release files ------------------------------------------------------------------------------------
    Step "9. The release files"
    Copy-Item -LiteralPath $setup -Destination $upload
    Copy-Item -LiteralPath $zip -Destination $upload
    $ffmpegZip = Join-Path $repoRoot "AREA51\TEMP\workbench-build\components\ffmpeg\$($components.ffmpeg.file)"
    if ((Get-Sha256 $ffmpegZip) -ne $components.ffmpeg.sha256) { throw "The mirrored FFmpeg ZIP does not match its pin." }
    Copy-Item -LiteralPath $ffmpegZip -Destination $upload
    if ($FfmpegSourceParts) {
        foreach ($part in @(Get-ChildItem -LiteralPath $FfmpegSourceParts -File -Filter "*.zip")) { Copy-Item -LiteralPath $part.FullName -Destination $upload }
    } else {
        Write-Warning "The FFmpeg source bundle is not in upload\ (no -FfmpegSourceParts). A public release must offer it next to the release."
    }
    foreach ($copy in @(Get-ChildItem -LiteralPath $upload -File)) {
        $original = @($setup, $zip, $ffmpegZip) | Where-Object { (Split-Path -Leaf $_) -eq $copy.Name } | Select-Object -First 1
        if ($original -and (Get-Sha256 $copy.FullName) -ne (Get-Sha256 $original)) { throw "$($copy.Name) changed while it was copied." }
    }

    # 10. Checksums, last ---------------------------------------------------------------------------------------------
    Step "10. SHA256SUMS.txt (last)"
    Write-Host ("  " + (Invoke-Python $releaseFiles sha256sums --folder $upload --out (Join-Path $upload "SHA256SUMS.txt")))

    # 11. What was built ----------------------------------------------------------------------------------------------
    Step "11. Built"
    $summary = [ordered]@{
        version = $version; file_version = $fileVersion; version_file = $semantic; commit = $commit; state = $state
        test_build = $testBuild; not_for_release = $notForRelease; validation_label = $ValidationLabel
        inno_setup = $toolsLock.version; signed = $false
        program = [ordered]@{ name = "VideoManglerWorkbench.exe"; sha256 = (Get-Sha256 $exe); bytes = (Get-Item -LiteralPath $exe).Length }
        installer = [ordered]@{ name = (Split-Path -Leaf $setup); sha256 = (Get-Sha256 $setup); bytes = (Get-Item -LiteralPath $setup).Length }
        portable_zip = [ordered]@{ name = $zipName; sha256 = (Get-Sha256 $zip); bytes = (Get-Item -LiteralPath $zip).Length }
        packaged_folder = (Get-Content -LiteralPath $fileList -Raw | ConvertFrom-Json | Select-Object count, bytes)
        out = $out
    }
    [System.IO.File]::WriteAllText((Join-Path $out "BUILD-SUMMARY.json"), ($summary | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
    Write-Host ("Media Manglers v{0} | commit {1} | {2}{3}" -f $version, $commit, $state, $(if ($testBuild) { " | Test build - not for public release" } else { "" })) -ForegroundColor Green
    Write-Host ("  program    {0}  {1:N0} bytes  {2}" -f $summary.program.sha256, $summary.program.bytes, $summary.program.name) -ForegroundColor Green
    Write-Host ("  installer  {0}  {1:N0} bytes  {2}" -f $summary.installer.sha256, $summary.installer.bytes, $summary.installer.name) -ForegroundColor Green
    Write-Host ("  portable   {0}  {1:N0} bytes  {2}" -f $summary.portable_zip.sha256, $summary.portable_zip.bytes, $summary.portable_zip.name) -ForegroundColor Green
    Write-Host "  release files and SHA256SUMS.txt: $upload" -ForegroundColor Green
}
finally {
    $env:TMP, $env:TEMP = $oldTmp, $oldTemp
}
