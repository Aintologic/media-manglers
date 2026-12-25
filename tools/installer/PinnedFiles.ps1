# Shared by Build-CheckedTools.ps1 and Build-PackagedRuntime.ps1: fetch a file the repository pins, and never use one
# that does not match. The script that dot-sources this sets $CacheRoot first.

function Get-Sha256 {
    param([Parameter(Mandatory)] [string]$Path)
    # .NET rather than Get-FileHash, which Windows PowerShell cannot find when it was started from PowerShell 7.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try { return [System.BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "").ToLowerInvariant() }
    finally { $stream.Dispose(); $sha.Dispose() }
}

function Get-FileHolder {
    # The programs that have a file open, as Windows' Restart Manager names them ("" when it cannot say).
    param([Parameter(Mandatory)] [string]$Path)
    try {
        if (-not ("MediaManglers.FileHolders" -as [type])) {
            Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
namespace MediaManglers {
  public static class FileHolders {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct Info {
      public int Pid; public System.Runtime.InteropServices.ComTypes.FILETIME Started;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string Name;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string Service;
      public int Type; public uint Status; public uint Session; [MarshalAs(UnmanagedType.Bool)] public bool Restartable; }
    [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)] static extern int RmStartSession(out uint h, int flags, StringBuilder key);
    [DllImport("rstrtmgr.dll")] static extern int RmEndSession(uint h);
    [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)] static extern int RmRegisterResources(uint h, uint files, string[] names, uint a, IntPtr b, uint c, IntPtr d);
    [DllImport("rstrtmgr.dll")] static extern int RmGetList(uint h, out uint needed, ref uint count, [In, Out] Info[] list, ref uint reasons);
    public static string Name(string path) {
      uint h; if (RmStartSession(out h, 0, new StringBuilder(64)) != 0) return "";
      try {
        if (RmRegisterResources(h, 1, new[] { path }, 0, IntPtr.Zero, 0, IntPtr.Zero) != 0) return "";
        uint needed, count = 16, reasons = 0; var list = new Info[16];
        if (RmGetList(h, out needed, ref count, list, ref reasons) != 0) return "";
        var names = new List<string>();
        for (int i = 0; i < count; i++) names.Add(list[i].Name + " (process " + list[i].Pid + ")");
        return string.Join(", ", names);
      } finally { RmEndSession(h); } } } }
'@
        }
        return [MediaManglers.FileHolders]::Name([System.IO.Path]::GetFullPath($Path))
    }
    catch { return "" }
}

function Invoke-FileStep {
    # A rename or removal that another program (antivirus, most often) may briefly hold up: tried again for a short,
    # bounded time, then stopped with the holder's name. Nothing is lost either way.
    param(
        [Parameter(Mandatory)] [scriptblock]$Step,
        [Parameter(Mandatory)] [string]$Path,
        [double]$WaitSeconds = 10
    )
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try { & $Step; return }
        catch {
            $cause = $_.Exception
            while ($cause.InnerException) { $cause = $cause.InnerException }
            $held = ($cause -is [System.IO.IOException] -or $cause -is [System.UnauthorizedAccessException]) -and
                -not ($cause -is [System.IO.FileNotFoundException] -or $cause -is [System.IO.DirectoryNotFoundException])
            if (-not $held) { throw }
            if ($clock.Elapsed.TotalSeconds -ge $WaitSeconds) {
                $holder = Get-FileHolder -Path $Path
                if (-not $holder) { $holder = "Another program (Windows could not say which)" }
                throw "$(Split-Path -Leaf $Path) could not be put in place or removed: $holder kept it open for $WaitSeconds seconds. Nothing was run or installed. Try the build again. ($Path)"
            }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Get-PinnedComponent {
    # The pinned file in the cache: downloaded once, over Windows' own checked connection, into a .partial file,
    # checked against its pinned size and SHA-256, and only then given its name. A file already there is checked every
    # time; one that no longer matches stops the build.
    param([Parameter(Mandatory)] $Part, [Parameter(Mandatory)] [string]$Key, [switch]$NoDownload)
    $folder = Join-Path $CacheRoot $Key
    $final = Join-Path $folder $Part.file
    if (Test-Path -LiteralPath $final -PathType Leaf) {
        $found = Get-Sha256 $final
        if ($found -eq $Part.sha256) { return $final }
        throw "$($Part.file) is not the approved file, so it was not used. The approved list says SHA-256 $($Part.sha256); the file has $found. Nothing was run or unpacked. Delete $final and build again to fetch it afresh."
    }
    if ($NoDownload) {
        throw "$($Part.file) is needed to check the build tools and is not in $folder. Re-run with -AllowToolDownloads to fetch it from $(([uri]$Part.url).Host)."
    }
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    $partial = "$final.partial"
    if (Test-Path -LiteralPath $partial) { Invoke-FileStep -Path $partial -Step { [System.IO.File]::Delete($partial) } }
    Write-Host "Downloading the pinned $($Part.name) ($($Part.file))" -ForegroundColor Cyan
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri $Part.url -OutFile $partial -Headers @{ "User-Agent" = "MediaManglers-build" }
    $size = (Get-Item -LiteralPath $partial).Length
    $found = Get-Sha256 $partial
    if ($size -ne [int64]$Part.size -or $found -ne $Part.sha256) {
        Invoke-FileStep -Path $partial -Step { [System.IO.File]::Delete($partial) }
        throw "$($Part.file) did not match its pin (size $size, SHA-256 $found). Nothing was used."
    }
    Invoke-FileStep -Path $partial -Step { [System.IO.File]::Move($partial, $final) }
    return $final
}
