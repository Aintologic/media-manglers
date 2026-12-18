# Windows-only inventory and three-system playback test (18 December 2026)

First step of the 18 December 2026 plan revision: one code base on Windows, Apple-chip macOS and Ubuntu 24.04,
keeping Python, Qt (PySide6) and local speech-to-text. This document lists every place in the repository that only
works on Windows, and records the first run of the three-system playback test. It changes no behaviour.

- Read at commit `df7f0ae` (v0.12.0), the whole tree: `src/`, both PowerShell scripts, `tools/`, `tests/`,
  `.github/`. Every Python platform branch (`os.name`, `sys.platform`), every `ctypes`/`winreg`/`msvcrt` use,
  every PowerShell launch, every Windows folder or environment variable, every `.exe` name and every packaging
  file was opened and read, not only matched by a search.
- "Ticket path" means what the ticket features need end to end: Find my bug reports, Review Media Inbox, the
  built-in player's moment view, the library, Whisper, and the app shell and packaging around them.

## Summary

**42 items need work, plus one that needs a decision.** 39 are Windows-only code or packaging; 3 are not
Windows code but block the three-system goal and were found while doing this (marked *Cross-platform gap*).

| Size | Meaning | Windows-only | Cross-platform gaps | All |
|---|---|---|---|---|
| S | under a day | 21 | 1 | 22 |
| M | one to three days | 13 | 1 | 14 |
| L | more than a week | 5 | 1 | 6 |
| | **Total** | **39** | **3** | **42** |

34 of the 42 are on the ticket path. A further 17 places use Windows calls but already have a working macOS and
Linux branch; they are listed at the end so nobody re-does them.

**The central fact.** All five Video Mangler workflows, including both ticket features (Find my bug reports is
Workflow 3, `-CodexEvidencePackage`; Review Media Inbox is Workflow 5, `-ReviewMediaInbox`), run through
`Video Mangler.ps1` (21,075 lines, 353 functions), started as Windows PowerShell with `-ExecutionPolicy Bypass`.
Nothing in those features runs on a Mac or Ubuntu until that path is replaced by Python (item A1). The Python
side is in much better shape: most of its Windows calls already have a macOS and Linux branch.

**The riskiest three.**

1. **A1, the PowerShell backend (L).** Largest item, and both ticket features depend on it.
2. **D4, privacy clean-up recognises only Windows paths (M).** The portable hand-off removes `C:\...` and
   `\\server\...` paths and the Windows user name, but not `/Users/...`, `/Volumes/...` or `/home/...`. Measured
   on Ubuntu, its final check then refuses the hand-off (safe, but the feature fails); any POSIX path the check
   does not recognise could pass through it and carry private folder and file names.
3. **E1, E3, H1 to H3, the app's own tools and packaging on macOS and Linux (L together).** The bundled FFmpeg,
   the private Python, the speech libraries and the build are Windows-only, and a Mac app started from Finder does
   not see Homebrew's folder. Without these nothing runs for an ordinary Mac user, and a Mac app for other people
   also needs signing, which costs money and is the operator's decision.

Cheap and important: **B1** (S). On macOS and Linux the "one Workbench at a time" lock does nothing today, so two
Workbenches can write the same library at once. Fix it before anyone tests on a Mac with real data.

## How to read the tables

- **Today on Mac/Linux:** *Breaks* (the feature fails), *Degrades* (it runs, with a weaker safety net, wrong
  folder or wrong words), *Unverified* (has a branch, not yet proven).
- **Size:** S under a day, M one to three days, L more than a week, for one engineer, including tests.
- **Risk:** what goes wrong if it is left or done badly. High means data loss, a privacy leak, or a feature that
  does not run.

## A. PowerShell backend and how it is started

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| A1 | `Video Mangler.ps1` (whole file); started from `src/media_manglers_workbench/command_builder.py:162-176` and `:466-505`, `app.py:5714-5735`, `bug_reports.py:1484-1507`, `app.py:3231` | Runs all five workflows. The Workbench builds `powershell -NoProfile -ExecutionPolicy Bypass -File "Video Mangler.ps1" ...` and reads its output. The script calls back into Python (`Invoke-MediaManglersPythonCli`, `:2539`) for helpers. | One Python job runner (`media_manglers.cli` already exists) with a versioned job and result, one workflow at a time, ticket path first (Workflows 3 and 5), behind the existing Workbench run, progress, Pause/Skip/Stop and history. Reference outputs frozen from synthetic inputs before each workflow moves. | Breaks | L | High | Yes |
| A2 | `src/media_manglers_workbench/tool_sources.py:116-129`, `resources.py:143` and `:176-183`, `dependencies.py:822-837` | Finds `powershell.exe` or `pwsh` and shows a PowerShell row in Settings > Dependencies, probed with `$PSVersionTable`. | Remove the row when A1 is done; until then accept `pwsh` and say PowerShell is only needed for the workflows not yet moved. | Degrades (row shows "needs setup") | S | Low | Yes |
| A3 | `settings.py:251`, `job_spec.py:56` and `:130`, `metadata.py:266`, `command_builder.py:164` | Default script path `.\Video Mangler.ps1`, written with a Windows separator. | Goes with A1; meanwhile build it with `Path`. | Breaks (wrong path) | S | Low | Yes |
| A4 | `command_builder.py:46-57`, `spelling_words.py:9` | Quoting for PowerShell, and the words list joined with `;` because `powershell -File` binds only the first value. | Goes with A1: the job file carries a real list. | Unverified under `pwsh` | S | Low | Yes |
| A5 | `app.py:10308-10319` | Diagnostic terminal opens a PowerShell console (`CREATE_NEW_CONSOLE`). | macOS: `open -a Terminal <folder>`; Ubuntu: `x-terminal-emulator` or `gnome-terminal --working-directory`; or drop the button. | Breaks | S | Low | No |
| — | Inside `Video Mangler.ps1`, part of A1 | Windows-only calls that each need a Python equivalent when ported: `$PythonExe = "py"` launcher default (`:8`); settings root from `APPDATA`/`USERPROFILE` (`:342-347`); `kernel32` `GetStdHandle`/`PeekNamedPipe` for timed prompts (`:1687-1712`); WinGet tool folders (`:1926-1944`); `Win32_Process` through `Get-CimInstance` for the process tree (`:3585`); `taskkill.exe /T /F` (`:3606`); `ntdll` `NtSuspendProcess`/`NtResumeProcess` for Pause (`:3620-3640`, item B4); `PriorityClass BelowNormal` (`:193`); `nvidia-smi` GPU check (`:6563`); Inbox lock with `FileShare.None` (`:16481-16486`, item F4); `Invoke-Item` to open folders (`:19231`, `:19807`, `:20217`, `:21069`). | Counted in A1 and the items named. | Breaks | (A1) | | Yes |
| A6 | `Audio Mangler.ps1` (10,728 lines; `$PythonExe = "py"` at `:7`) | Standalone audio script the Workbench does not use. | Operator decision already pending (project truth, Wave 11): retire it (S) or port it into the engine (L). | Breaks | Decision | Low | No |

## B. Processes and system calls

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| B1 | `src/media_manglers/core/app_locks.py:21-125` | Windows named mutexes: "Media Manglers is running" (for the installer) and "one Workbench at a time" (both editions share one library and settings folder). Elsewhere both return "no lock" and every Workbench may start. | A lock file in the local data folder held with `fcntl.flock` for the life of the process (the pattern already exists in `recording_records.py:1197-1210`); the OS lets go when the process ends. | Degrades: two Workbenches can write one library | S | High | Yes |
| B2 | `src/media_manglers_workbench/child_jobs.py:1-90` | Puts every run's process in a Windows job object set to kill-on-close, so a crashed Workbench never leaves a hidden or paused FFmpeg, Whisper or backend running. Elsewhere it does nothing. | Start children in their own process group; Linux: `prctl(PR_SET_PDEATHSIG)`; macOS: a parent-death watch (a pipe the child's wrapper reads, or `kqueue` `NOTE_EXIT`) that ends the group. | Degrades: orphans after a crash | M | Med | Yes |
| B3 | `runner.py:148-158`, `core/streaming_progress.py:60-70`, `dependencies.py:62-80` | Stop: `taskkill /T /F` ends the whole tree. Elsewhere only the direct child is ended, so FFmpeg started by a launcher or the backend keeps running. | One shared helper: `start_new_session=True` at start, then `os.killpg` with SIGTERM, then SIGKILL. | Degrades | S | Med | Yes |
| B4 | `Video Mangler.ps1:3620-3640` (Pause and Resume) | Suspends and resumes the run's process tree through `ntdll`. | `os.killpg(group, SIGSTOP / SIGCONT)` in the Python runner (with A1). | Breaks | S | Med | Yes |
| B5 | `core/safe_write.py:1037-1290`; `core/race_video/render.py:640-725` (`process_alive`, `process_start_time`) | Names the program holding a file (Restart Manager), reads process start times and parents to tell the app's own processes from others and to survive process-number reuse. Elsewhere: no holder names, no parents, start time only from `/proc` (none on macOS). | `psutil` (one dependency, all three systems: `create_time`, `ppid`, `open_files`), or `/proc` on Linux plus `ps`/`lsof` on macOS. | Degrades | M | Med | Yes |
| B6 | `core/raw_bin_library.py:897-917` and `:338`; `core/voice_track.py:2196` | Raw bin scan at below-normal CPU and background disk priority; its FFmpeg children below normal. Elsewhere `os.nice(10)`, CPU only. | Linux `ionice` class idle (or the `ioprio_set` call); macOS `setiopolicy_np` or `taskpolicy -b`. | Degrades (disk priority) | S | Low | No |
| B7 | `core/whisper_fit.py:138-170` (used by `app.py:543-547`, `providers/whisper_local.py:845`) | Reads total and free memory to pick a Whisper model that fits. Windows API, else `/proc/meminfo`; macOS has neither, so the fit is unknown there. | `psutil.virtual_memory()`, or `sysctl hw.memsize` plus `vm_stat` on macOS. | Degrades on macOS | S | Med | Yes |

## C. The registry

All three registry reads are already guarded and fall back correctly; nothing to do (see "Already portable"):
`core/speech_setup.py:244-256` (long paths), `theme.py:635-650` (Windows app mode, asked only when Qt cannot
say), `play_targets.py:20-25` and `:226-250` (VLC install folder).

## D. Paths, drive letters and the app's folders

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| D1 | `src/media_manglers_workbench/settings.py:187-240` versus `src/media_manglers/core/user_folders.py:105-125` | Two rules for the app's folders. `settings.py` uses `USERPROFILE`/`APPDATA`/`LOCALAPPDATA` and falls back to `~/AppData/Roaming` and `~/AppData/Local`; `user_folders` knows macOS (`~/Library/Application Support`) and Linux (XDG). On a Mac the settings, logs and temp folder land in `~/AppData/...` while the library and add-ons land in `~/Library/...`. | One rule: `settings.py` asks `user_folders`. Windows paths unchanged. | Degrades (split, wrong place) | S | Med | Yes |
| D2 | `tool_sources.py:74`, `:84`, `:117` (`ffmpeg\bin\ffmpeg.exe`, `python\python.exe`); `core/private_runtime.py:37-80`; `providers/whisper_local.py:602`, `:739` | The app's own FFmpeg and Python are found by Windows file names written with backslashes, and "is this our private Python" checks for `python.exe`/`pythonw.exe`. On POSIX the joined path is one file name with backslashes in it, so the bundled tools are never found and the speech add-ons are never loaded. | One helper for executable names per system and `Path` parts, not backslash strings. | Breaks (bundled tools) | S | High | Yes |
| D3 | `core/review_relocation.py:20`, `:37`, `:146-175`, `:316-323`, `:372-373` | Inbox relocation tool: paths handled with `ntpath`, absolute paths must match `^[A-Za-z]:`, and destinations "must be on the approved C volume". | `pathlib` and the per-machine root mapping of D5; "system volume" instead of `C:`. | Breaks | M | Med | Yes |
| D4 | `core/session_review.py:1225-1300` and `:1385-1405` (compare `app.py:6470`, which already checks `/users/` and `/home/`) | Privacy clean-up for the portable hand-off: removes and counts drive-letter and UNC paths, `\users\<name>`, `%TEMP%`/`%APPDATA%` folders and `USERNAME`. POSIX paths such as `/Users/<name>/...`, `/Volumes/<drive>/...`, `/home/<name>/...` and `/media/...` are neither removed nor counted. | One OS-neutral detector used by every export: absolute POSIX paths, the home folder, mount roots, the user name from `getpass`; tests with macOS and Linux samples. | Breaks or leaks: measured on Ubuntu, the check refuses the hand-off (it fails closed on the Linux output folder it cannot clean); a POSIX path it does not recognise is neither removed nor counted | M | High | Yes |
| D5 | Recording keys by absolute path: `core/review_inbox.py:63`, `core/review_ledger.py:66`, `core/review_orchestration.py:663-848`, the library's recordings, the never-use list, AI Video Editor bindings | A recording is known by its absolute path. A recording at `D:\...` on the PC is `/Volumes/...` on the Mac, so the Mac sees every recording as new and every record as missing. The full-hash identity (`recording_identity`) exists but paths are the everyday key. | Library-level source root, path relative to it, per-machine root mapping and a "Locate folder" action; the full hash confirms before records are reused. | Degrades (no carry-over between machines) | L | High | Yes |
| D6 | `core/review_orchestration.py:233`, `:460-467`; `core/review_preparation.py:911-1137`; `core/inbox_move.py:389` | Path comparison mixes `os.path.normcase` (lower-cases only on Windows) with `str.casefold()` (always). Linux is case-sensitive, macOS normally is not, so the same rules give different answers on each. | One `path_key()` rule, aware of whether each root's volume is case-sensitive, used everywhere. | Degrades | M | Med | Yes |

## E. Tool lookup (FFmpeg, Python, speech libraries, web tools)

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| E1 | `src/media_manglers_workbench/tool_sources.py:47-140`, `:220` | One table of where each tool lives: `.exe` names, WinGet links and packages, `Program Files`, `SystemRoot`, Windows install pages and `winget install` commands shown in Settings > Dependencies. No Homebrew or Linux folders. A Mac app started from Finder gets a short PATH without `/opt/homebrew/bin`, so a Homebrew FFmpeg is not found at all. | Ship FFmpeg on all three (preferred, as on Windows); per-system standard folders (`/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin`); per-system install hints (`brew`, `apt`). | Breaks on macOS unless bundled | M | High | Yes |
| E2 | `src/media_manglers_workbench/dependencies.py:195-214` | Finds other Pythons through the `py -3` launcher and `where`. | `python3` on PATH and the standard folders; the packaged app uses its own. | Degrades | S | Low | Yes |
| E3 | `tools/installer/speech-lock.json:5` and its 23 wheels (11 are `win_amd64`, including `torch`, `numpy`, `numba`, `tiktoken`); checked by `core/speech_setup.py:307-310` | The speech libraries downloaded at first launch are pinned for Windows x64 only; setup correctly refuses any other system. | One lock per system (`macosx_*_arm64`, `manylinux_*_x86_64`) with the same SHA-256 discipline and the same one-question first launch. | Breaks (no local speech-to-text) | M | High | Yes |
| E4 | `core/web_tools.py:98-103`; `tool_sources.py:87-105` | yt-dlp and Deno are downloaded as `yt-dlp.exe` and `deno-x86_64-pc-windows-msvc.zip`. | Per-system release assets, each pinned by SHA-256. | Breaks (web video) | S | Low | No |

## F. File locking and safe writes

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| F1 | `core/safe_write.py:452-500` | Replace a file and keep the old one as a backup in one step (`ReplaceFileW`). Elsewhere: two renames, so for a moment the target is missing, and a crash between them leaves only the backup. | Hard-link the target to the backup name, then `os.replace` the new file over the target: atomic, and the backup is never missing. | Degrades | S | Med | Yes |
| F2 | `core/safe_write.py:637-653`, `:1037-1125` | The "wait up to ten seconds per file, thirty per step, then name the program holding it" rule is built on Windows sharing violations and the Restart Manager. On macOS and Linux an open file is not locked, so the wait rarely triggers and no holder is ever named; network shares behave differently again. | Keep the rule for what POSIX does refuse (`EBUSY`, `ETXTBSY`, `EACCES` on shares); name holders with `lsof` where available; state the per-system behaviour in the project truth. | Degrades | M | Low | Yes |
| F3 | `core/safe_write.py:592-625`; `core/file_steps.py:64-82` | Move to the Recycle Bin (`SHFileOperationW`), used by the uninstaller's "Also remove my settings and library". Elsewhere it raises "only available on Windows". | macOS Trash (`NSFileManager trashItemAtURL`), Linux freedesktop Trash (`gio trash`), or the `send2trash` package. | Breaks (uninstall clean-up only) | S | Low | No |
| F4 | `core/inbox_records.py:535-640`; `Video Mangler.ps1:16481-16486` | The Inbox lock. Python already uses `fcntl.flock` off Windows, but the PowerShell host takes the same lock with `FileShare.None`; whether .NET on macOS/Linux and Python's `flock` see each other is unproven. | Goes away with A1 (one Python holder). Until then, do not run the Inbox under `pwsh`. | Unverified | S | Med | Yes |
| F5 | `core/recording_records.py:158-180`; `core/downloads.py:116`; `core/safe_write.py:857-875` | Explains file errors by Windows error numbers (access denied 5, sharing 32/33, disk full 39/112, read-only file). Elsewhere a read-only file or a held database gets a vaguer message. | Map the matching `errno` values (`EACCES`, `EROFS`, `EBUSY`, `ENOSPC`, `EIO`) to the same plain words. | Degrades (messages) | S | Low | Yes |

## G. Screens, fonts and words

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| G1 | `src/media_manglers_workbench/theme.py:182`, `:271`, `:320`; `app.py:10964-10972` | Every screen is drawn in Segoe UI, measured with Windows' GDI font engine; the UI rules' fit checks were made that way. Qt substitutes another font elsewhere, so text can clip or wrap differently. | A per-system font stack (Segoe UI; the macOS system font; Ubuntu or Noto Sans), or one bundled open font everywhere; repeat the section-10 fit checks on each system at every text size. | Degrades (layout) | M | Med | Yes |
| G2 | `core/frame_render.py:569-600` (used by `core/race_video/render.py:62`) | Text burnt into stills and contact sheets uses `C:\Windows\Fonts\segoeui.ttf`; elsewhere FFmpeg's default font, which needs fontconfig in the FFmpeg build. | Ship one open font with the app and point `fontfile` at it on every system. | Degrades | S | Low | No |
| G3 | `command_builder.py:211`, `:350`, `:358`, `:376`; `metadata.py:1353`; `app.py:399` | The "Open output in Explorer" option and its wording. | Wording per system (Finder, Files); opening through `QDesktopServices` as the rest of the app does. | Degrades (wording) | S | Low | Yes |
| G4 | 39 user-facing strings in `src/media_manglers_workbench/` name Windows, Explorer, PowerShell, Task Manager or the Recycle Bin (for example `tool_sources.py:193` "Part of Windows") | Help, readiness rows, install guides and messages assume Windows. | One pass with per-system wording where the words differ. | Degrades (wording) | M | Low | Yes |
| G5 | `tools/gui/Capture-WorkbenchHelpScreenshots.py` | Help screenshots rely on the Windows Fonts folder (`QT_QPA_FONTDIR`). | Per-system font folder, or the bundled font of G1. | Breaks | S | Low | No |

## H. Build, installer, release, CI and tests

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| H1 | `tools/gui/Build-VideoManglerWorkbench.ps1` (760 lines); `VideoManglerWorkbench.pyinstaller.spec:7-9`, `:62-68`, `:82-87`; `VideoManglerWorkbench.manifest`; `VideoManglerWorkbench.version.txt`; `assets/Video Mangler.ico` | Builds the Workbench with PyInstaller on Windows: build-only Python 3.12.10 embeddable (amd64), Windows icon, manifest and version resource, DLL/PYD parity check, offscreen smoke launch. | One Python build script; PyInstaller on each system: a macOS arm64 `.app` (`.icns`, `Info.plist`, hardened runtime), an Ubuntu 24.04 x86_64 folder; the same parity and smoke checks. | Breaks | L | High | Yes |
| H2 | `tools/installer/MediaManglers.iss` (Inno Setup 7.1.1); `tools/installer/Build-MediaManglersRelease.ps1`; `tools/installer/release_files.py`; the portable ZIP | Windows installer, uninstaller and portable ZIP. | macOS: a signed and notarized DMG (Developer ID, a paid Apple membership: the operator's decision); Ubuntu 24.04: one self-contained package (an AppImage if a clean-system test passes, else a `tar.gz`). macOS will also ask the user for access to external drives and the Desktop/Documents folders. | Breaks | L | High | Yes |
| H3 | `tools/installer/components.lock.json`; `tools/installer/Build-PackagedRuntime.ps1`; `tools/installer/packaged_runtime.py`; `tools/installer/ffmpeg-source-pins.json` with `ffmpeg_source_bundle.py` | The app's own tools: Python 3.12.10 embeddable for Windows amd64 and FFmpeg 8.1 win64 GPL shared, pinned by SHA-256, with the GPL source offer. | Per-system pins (a standalone Python build for macOS arm64 and Linux x86_64; FFmpeg builds for both) with the same source offer, and every nested binary signed on macOS. | Breaks | L | High | Yes |
| H4 | `tools/release/Build-Exe.ps1` (369 lines) | Older release builder. | Retire, or fold into H1. | Breaks | S | Low | No |
| H5 | `tools/smoke/*.ps1` (3), `tools/validation/*.ps1` (5), `tools/benchmarks/Run-BenchmarkSuite.ps1`; `tools/validation/run_wave7_check.py:445-453` (`kernel32`, `ntdll`) | Smoke, validation and benchmark scripts in PowerShell or Windows calls. | Python equivalents when each is next needed. | Breaks | M | Low | No |
| H6 | `.github/workflows/privacy-check.yml` | The only CI: the privacy check on Ubuntu. No tests or builds run in CI on any system. | A matrix on Windows, macOS (Apple chip) and Ubuntu 24.04 running the playback check, the portable part of the suite and a build smoke test, plus real-hardware smoke tests before any release. | n/a | M | Med | Yes |
| H7 | `tests/` (37 platform checks; PowerShell functions tested by parsing `Video Mangler.ps1`, which needs PowerShell); `CLAUDE.md` test commands | The suite is run only on Windows today. See "Existing test suite on Ubuntu" below for what happens elsewhere. | Mark Windows-only tests as such; make the rest pass on all three; run them in H6. | See below | M | Med | Yes |

## I. Cross-platform gaps that are not Windows code

| # | Where | What it does | Cross-platform replacement | Today on Mac/Linux | Size | Risk | Ticket path |
|---|---|---|---|---|---|---|---|
| I1 | The built-in player (`review_player.py`, Qt `QMediaPlayer`) | Qt's own FFmpeg (7.1.3 in PySide6 6.11.1) decodes AV1 only with hardware support. Measured here on Ubuntu: an AV1 recording opens, its clock runs, **no picture appears and no error is raised**. H.264 and HEVC played. OBS can record AV1. Whether Windows and the Mac decode AV1 depends on their hardware; the playback test's `--file` answers it on each machine. | Detect "playing, no frames" and say so; a review copy in H.264 made with our own FFmpeg for AV1 sources; or a Qt build with a software AV1 decoder. | Breaks for AV1 without hardware decode | M | High | Yes |
| I2 | `providers/whisper_local.py:279-289`, `:552-564`; `Video Mangler.ps1:6563` | Whisper's graphics-card path is NVIDIA CUDA only. An Apple-chip Mac transcribes on the processor. | Measure processor speed on a long recording on the Mac first. If too slow, add a Mac engine (whisper.cpp with Metal or Core ML, or faster-whisper) behind the same `whisper_local` seam, with the same seeded, filtered output. | Degrades (speed unknown) | L | High | Yes |
| I3 | Packaging for Ubuntu (H2) | Qt 6.5 and later needs `libxcb-cursor0` (and on a minimal install `libxkbcommon-x11-0`, `libxcb-icccm4`, `libxcb-keysyms1`, `libxcb-xkb1`) to open a window. Without them the app aborts before any window, with no message a user can act on (measured). | The package declares or carries them; the playback check already says what to install. | Breaks on minimal installs | S | Med | Yes |

## Already portable (checked, nothing to do)

These use Windows calls but already have a working macOS and Linux branch:

- Hidden console windows: every `creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)` (is 0 elsewhere), and `runner.py:47-52`.
- `core/user_folders.py:38-102`: Videos and Music folders (Windows known folders; macOS Movies; XDG on Linux), and `settings_root()` / `local_data_root()` at `:105-125`.
- `core/user_folders.py:273-290`: the recordings-drive check compares volumes by `st_dev`, not drive letters.
- `core/speech_setup.py:244-256`: long-path check returns "fine" off Windows.
- `theme.py:635-650`: system theme asks Qt first, the registry only on Windows.
- `play_targets.py:226-300`: VLC lookup (registry and Program Files on Windows; `/Applications` and `~/Applications` on macOS; PATH on Linux).
- `video_open.py:1029-1037`: "show in folder" uses `explorer /select` on Windows and opens the folder elsewhere.
- `app.py:10964-10972`: the GDI font engine is asked for only on Windows.
- `core/zip_writer.py:21-30`: extended-length `\\?\` paths only on Windows.
- `core/safe_write.py:203-230`, `core/race_video/project.py:70-85`: atomic rename, with the folder flushed on macOS and Linux.
- `core/inbox_records.py:546-553`, `core/recording_records.py:1199-1210`: file locks use `fcntl.flock` off Windows.
- `core/safe_write.py:1154-1162`, `core/race_video/render.py:665-697`: "is this process alive" uses `os.kill(pid, 0)` off Windows.
- `core/frame_render.py:416`, `tool_sources.py:308`: FFprobe's name beside FFmpeg with or without `.exe`.
- `core/downloads.py:72`: certificate checks through `truststore`, which uses the system's own store on all three.
- `build_identity.py:143-156`: git identity with a hidden window only on Windows.
- `core/raw_bin_library.py:897-907`: lower CPU priority with `os.nice` off Windows (disk priority is B6).
- The built-in player: Qt Multimedia with Qt's FFmpeg backend ships inside the PySide6 wheel on each system (proved on Ubuntu below; Windows and macOS by the operator's runs).

## Playback test

`tools/validation/playback_check.py` opens one recording in the Workbench's own built-in player
(`ReviewPlayerWindow`: the same window, `QMediaPlayer`, `QVideoWidget` and sound output the app uses), asks it to
start on audio Track 2 the way a page does, plays three seconds and checks: it opened; its length; both audio
tracks are seen and Track 2 is the one heard; the playhead moved three seconds; video frames reached the picture
at the right size; no player error. `tests/test_playback_three_systems.py` runs the same check inside the test
suite, and also checks the sample is the committed file.

The sample, `tests/fixtures/media/synthetic-two-track-5s.mkv` (133 KB), is synthetic: FFmpeg's test picture and
two generated sounds, nobody's recording. See `tests/fixtures/media/README.md` for how it was made.

The check changes nothing on the computer: its settings are held in memory, it never touches the Workbench's own
settings, library or never-use list, and it writes only its JSON report into the checkout's `AREA51/TEMP` folder.
`--file` plays one of your own recordings instead, read only; that report names the file, so keep it local.

### Result on Ubuntu 24.04 (this run)

Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3, PySide6 6.11.1 (Qt 6.11.1, Qt's FFmpeg 7.1.3), commit `df7f0ae`
plus this change. No sound card in this machine, so sound was decoded but not heard.

| Run | Result | Opened | Tracks | Heard | Playhead after 3 s | Frames |
|---|---|---|---|---|---|---|
| Synthetic sample, no window (`offscreen`) | **PASSED** | 0.03 s | 2 (Mic, Game) | Track 2 | 3.03 s | 91 at 320x180 |
| Synthetic sample, real X11 window (`xcb`, `--show`) | **PASSED** | 0.19 s | 2 (Mic, Game) | Track 2 | 3.03 s | 91 at 320x180 |
| Synthetic HEVC 1080p60, two tracks (`--file`, not committed) | **PASSED** | 0.03 s | 2 | Track 2 | 3.04 s | 183 at 1920x1080 |
| Synthetic AV1 1080p60, two tracks (`--file`, not committed) | **FAILED** | 0.03 s | 2 | Track 2 | 3.03 s | **0** (no hardware AV1 decoder; see I1) |

The `xcb` run first aborted until `libxcb-cursor0` and four other X11 libraries were installed (I3); the check
now says so before Qt can abort.

### Run steps

All three use Python 3.12 and PySide6 6.11.1, the versions the Windows build uses. Each run prints PASSED or
FAILED with the details and writes a JSON report under `AREA51/TEMP/playback-check/`. Add `--show --sound` to
watch and hear it, and `--file` with the full path of one of your own recordings to try your real formats.

**Windows 11** (PowerShell, in the Media Manglers folder that already has the build-only Python):

```
git fetch origin claude/mm-cross-platform-inventory
git switch claude/mm-cross-platform-inventory
AREA51\TEMP\workbench-build\python-3.12.10-embed-amd64\python.exe tools\validation\playback_check.py
```

**macOS on an Apple chip** (Terminal; needs Python 3.12 from python.org, the macOS 64-bit universal2 installer):

```
git clone --branch claude/mm-cross-platform-inventory https://github.com/aintologic/media-manglers.git ~/media-manglers-xplat
cd ~/media-manglers-xplat
python3.12 -m venv AREA51/TEMP/venv
AREA51/TEMP/venv/bin/python -m pip install PySide6==6.11.1
AREA51/TEMP/venv/bin/python tools/validation/playback_check.py
```

**Ubuntu 24.04** (Terminal):

```
sudo apt install git python3.12-venv libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libpulse0 libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-xkb1
git clone --branch claude/mm-cross-platform-inventory https://github.com/aintologic/media-manglers.git ~/media-manglers-xplat
cd ~/media-manglers-xplat
python3.12 -m venv AREA51/TEMP/venv
AREA51/TEMP/venv/bin/python -m pip install PySide6==6.11.1
AREA51/TEMP/venv/bin/python tools/validation/playback_check.py
```

As a test in the suite, on any of the three: `python -m pytest tests/test_playback_three_systems.py -q -p no:cacheprovider -o "pythonpath=."`

## Existing test suite on Ubuntu

The full existing suite was run once on Ubuntu 24.04 (x86_64, Python 3.12.3, PySide6 6.11.1, no PowerShell
installed), in four parallel processes with `tools/validation/run_tests_parallel.py`, to measure how much of it is
Windows-bound. All 3,287 tests collect.

**2,893 passed, 296 failed, 138 skipped, in 17.8 minutes.** Read from the failure messages, the failures group as:

| Cause | Failing tests | Item |
|---|---|---|
| The test starts `powershell` or `powershell.exe` (the backend, or a test that parses `Video Mangler.ps1`), which is not there | 125 | A1, H7 |
| The Wave 7 check tool uses Windows-only calls (`creationflags`, `kernel32`, `ntdll`) | 26 | H5 |
| Inbox relocation accepts only drive-letter paths ("Ledger path must be ...") | about 26 | D3 |
| A file held by another program is not refused on Linux, so the wait-and-name rule never starts | about 16 | F2 |
| Tests that call Windows-only commands or calls directly (`tasklist`, `ctypes.windll`) | 7 | H7, F3 |
| Tool lookup expects Windows folders and `.exe` names | about 7 | D2, E1 |
| The portable hand-off is refused: its privacy check, built on Windows path rules, finds the Linux output folder it cannot clean | 4 directly, more behind the backend | D4 |
| Other, single causes (path case, timing, Linux sound plug-ins, the AI Video Editor's run) | the rest | D6 and others |

What passed matters too: the built-in player's tests (`test_review_player.py`), the library and Inbox records,
Find my bug reports' page, the Inbox scan, `whisper_local` and voice detection all passed in full on Ubuntu, and so
did the new playback test. The ticket path's Python and Qt code largely runs; what does not is the PowerShell
backend behind it and the Windows-only rules listed above. Logs stay local (`AREA51/TEMP/test-runs/`).

## Suggested order (for the plan, not approved work)

1. Cheap safety fixes that protect real data on a Mac: B1, D1, D2, F1.
2. The privacy detector, D4, before anything is exported on a Mac or Ubuntu.
3. The Python job runner for the ticket path (A1, with B2 to B4), proved headless on all three with the
   synthetic fixtures before any screen work.
4. Tools and packaging per system (E1, E3, H1 to H3, I3), with the Mac signing decision before an outside pilot.
5. Recording roots across machines (D5, D6), then the measurements: Whisper speed on the Mac (I2) and the real
   recording formats through `--file` (I1).
