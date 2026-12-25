# Video Mangler Workbench Deployment

## Build and test from a fresh clone

Everything below runs from the repository root on 64-bit Windows 10 or 11. Nothing is installed
system-wide by these steps: the build-only Python and its packages go into the repository's
git-ignored `AREA51\TEMP\workbench-build` folder.

You need, once:

- Git, to clone the repository.
- The Windows SDK, for its manifest tool (`mt.exe`), which the build uses to check the
  executable's high-DPI manifest: `winget install --id Microsoft.WindowsSDK.10.0.26100 -e`.
- FFmpeg (includes FFprobe), which many tests use, on `PATH`: `winget install --id Gyan.FFmpeg -e`.
  Open a new PowerShell window after installing it.
- An internet connection for the first build, which downloads Python 3.12.10 from Python.org, pip, and
  the PySide6 and PyInstaller packages from PyPI. Each file is checked against the approved list
  before it is used.
- A short folder path for the clone. Some tests create files more than 200 characters deep inside
  the repository, and Windows refuses paths longer than 260 characters unless long-path support is
  turned on. A clone at a path of 35 characters or fewer, such as `C:\src\media-manglers`, passes
  every test; a clone 53 characters deep failed tests in `tests\test_review_inbox_relocation.py`
  with `unable to open database file`.

1. Clone the repository into a short folder and open PowerShell in it:

   ```powershell
   git clone https://github.com/Aintologic/media-manglers.git C:\src\media-manglers
   cd C:\src\media-manglers
   ```

2. Build the Workbench. The first build also sets up the build-only Python; later builds can leave
   out `-InstallBuildDependencies -AllowToolDownloads`:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File tools\gui\Build-VideoManglerWorkbench.ps1 -Engine PyInstaller -InstallBuildDependencies -AllowToolDownloads -UsePython312BuildRuntime -SmokeTest
   ```

   It ends with `Video Mangler Workbench standalone build complete.` and the build identity, which
   says `CLEAN` only when `git status` shows no changes, untracked files included. The program is
   `dist\VideoManglerWorkbench\VideoManglerWorkbench.exe`; the whole `dist\VideoManglerWorkbench`
   folder is what a release zips.

3. Add the test-only packages to the same build-only Python, checked the same way (this also works
   without step 2, when you only want to run the tests):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File tools\installer\Build-CheckedTools.ps1 -TestTools -Install -AllowToolDownloads
   ```

4. Run the whole test suite, spread over up to six processes. It prints one `PASSED` or `FAILED`
   line at the end and keeps each process's log under `AREA51\TEMP\test-runs\<time>\`:

   ```powershell
   AREA51\TEMP\workbench-build\python-3.12.10-embed-amd64\python.exe tools\validation\run_tests_parallel.py
   ```

   Tests never use your own Workbench settings, library or folders: `tests\conftest.py` points
   every one of them at scratch folders inside the clone, so do not set the `MEDIA_MANGLERS_*`
   folder variables yourself for a test run. About 30 tests are skipped, each with its reason: most
   compare today's code with a commit from the project's earlier development history, which a
   clone of this repository does not contain, and two need uncommitted local recording cases.
   A test that fails only in the parallel run can be checked by running its file on its own (see
   below) before treating it as a real failure.

To run one test file instead, set `$env:QT_QPA_PLATFORM = 'offscreen'` (or the GUI tests open
real windows) and run `AREA51\TEMP\workbench-build\python-3.12.10-embed-amd64\python.exe -m pytest tests\<file>.py -q -p no:cacheprovider -o "pythonpath=."`.
Before contributing, see `tools/privacy/README.md` for the privacy check that every pull request
must pass.

## How the build works

The supported Windows build uses PyInstaller in one-folder mode. PyInstaller uses a prebuilt Windows bootloader and packages the existing Python and Qt modules without compiling the Workbench through a C/C++ toolchain.

Qt for Python's official `pyside6-deploy` configuration remains checked in as a diagnostic reference. It is not the default on an operator workstation. Even with low-memory mode, one compiler job, and link-time optimization disabled, the Nuitka path exhausted Windows commit on the validation host (`0xC000012D`, `STATUS_COMMITMENT_LIMIT`). The wrapper refuses that engine unless `-Engine PySideDeploy -AllowNuitkaBuild` is explicitly supplied.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\gui\Build-VideoManglerWorkbench.ps1 -Engine PyInstaller -InstallBuildDependencies -AllowToolDownloads -UsePython312BuildRuntime -SmokeTest
```

`-InstallBuildDependencies` installs the declared PySide6 and PyInstaller versions only into the project-scoped build environment under the repository's local-only `AREA51\TEMP\workbench-build` folder (override with `-BuildRoot`). `-UsePython312BuildRuntime` uses Python.org's embeddable Python 3.12.10; without it the build makes a virtual environment on the full Python 3.12.10 from Python.org, which it fetches itself, so a Python installed on the PC is never used. `-AllowToolDownloads` explicitly permits downloading the files on the approved list. The build does not download a compiler, does not compile a bootloader, and does not change the machine's registered Python installation.

### Every build tool is checked before it is used

`tools\installer\build-tools.lock.json` is the approved list: the exact version, official source and SHA-256 of pip, the full Python and every package, dependencies included. The embeddable Python is in `tools\installer\components.lock.json`, because the app ships it too. `tools\installer\Build-CheckedTools.ps1` runs at the start of every build:

- a downloaded file is checked before it is run, unpacked or installed. One that does not match is deleted;
- pip installs offline, from the checked files only, and stops if a package needs one that is not on the list;
- what an earlier build left is checked file by file: Python, its path file and every package. Bytecode (`__pycache__`) is removed, never trusted;
- anything changed, missing or not on the list stops the build with `BUILD STOPPED:` and the file's name, before any of it has run.

To set the tools up afresh after such a stop:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\installer\Build-CheckedTools.ps1 -Clean -Install -AllowToolDownloads
```

Some things are used as they are installed on the PC and are not checked here: Windows and PowerShell, Git, the Windows SDK's `mt.exe`, and a C/C++ compiler for the `PySideDeploy` engine, which stops if there is none.

## Changing a build tool's version

A version changes only by an edit to the approved list, reviewed like any other change. No build changes it.

1. Take the new version's file name, address, size and SHA-256 from the publisher's own record: `https://pypi.org/pypi/<name>/<version>/json` for a package, Python.org's release page for Python, and the `pypa/get-pip` repository for pip. Read the release notes and check that the version has no known vulnerability and that its licence still fits.
2. Download the file yourself and confirm that its SHA-256 is the published one (`Get-FileHash <file>`).
3. Edit that entry in `tools\installer\build-tools.lock.json`. Setuptools and truststore are also in `components.lock.json`, and the two lists must agree; the embeddable Python is only there, and the full Python must be the same version. If the new version needs another package, add an entry for it too. Nuitka is published only as source, so its entry also has the SHA-256 of the package built from it.
4. Set the tools up afresh with the command above, once for each route and engine (`-Route Python312` or `Venv`, `-Engine PyInstaller` or `PySideDeploy`) and once with `-TestTools`. A package missing from the list stops it by name.
5. Run the whole test suite, and give the publisher's record and the results in the pull request. If PySide6 or PyInstaller changed, `THIRD_PARTY_NOTICES.txt` changes with it.

The required output is:

```text
dist\VideoManglerWorkbench\VideoManglerWorkbench.exe
```

The standalone folder also contains the proven `Video Mangler.ps1` backend, the `python-core` helper source, glossaries, icon, version, license, third-party notices, and a `licenses` folder with the licence texts of the components the package bundles.

It also carries Media Manglers' own tools in its `runtime` folder (installer plan, Stages 4 and 5), assembled by `tools\installer\Build-PackagedRuntime.ps1` from parts pinned by SHA-256 in `tools\installer\components.lock.json`. The build fetches each part once into `AREA51\TEMP\workbench-build\components` (a `.partial` file, checked, then renamed) and stops on any mismatch:

- `runtime\python`: the Python 3.12.10 embeddable package, Microsoft's C++ runtime DLLs beside `python.exe` (accepted only when they match their pins and carry a valid Microsoft signature), a static `python312._pth`, the Whisper code (a wheel built here from the pinned source with the pinned setuptools, no pip), truststore, the start-up hook that gives this Python its downloaded speech libraries, and `speech-lock.json` (the speech libraries the first-launch setup downloads). Everything is compiled to bytecode at build time.
- `runtime\ffmpeg`: `bin` from the pinned FFmpeg-Builds win64 gpl-shared 8.1 build, without ffplay, with its `LICENSE.txt` and a `README.txt` saying where its source is offered. The build checks it against `tools\installer\ffmpeg-needs.json`, every encoder, decoder, filter and format the app uses, and stops if one is missing.

The speech libraries and Whisper models are not in the package; the app downloads them on the user's PC after asking. `tools\installer\ffmpeg_source_bundle.py` builds FFmpeg's complete Corresponding Source, and a mirror of the pinned FFmpeg file, from `tools\installer\ffmpeg-source-pins.json`; both are kept for publishing next to a release, never published by the build.

The checked-in Per-Monitor V2 manifest is embedded by PyInstaller while it assembles the executable. The wrapper reads that resource back with the Windows SDK manifest tool and fails the build if `PerMonitorV2` is absent; it does not rewrite the finished PyInstaller executable.

Before smoke launch, the wrapper also checks every bundled PySide6 and shiboken6 DLL/PYD against the SHA-256 of its build-runtime source. It retries any mismatched PyInstaller copy once and fails the build if parity is not restored. This prevents a damaged Qt import table from reaching an operator package.

Use `-DryRun` to inspect the selected deployment command without building. Use `-SmokeTest` to launch the packaged executable offscreen, once, from fresh settings, and require a clean exit within 30 seconds; a launch still running then is recorded (what was running, the app's log, where each thread was waiting) and fails the build (159). `-Clean` removes both the prior output and project-scoped build runtime (downloaded files stay, and are checked again); omit it for normal repeat builds.

## Building the two editions: the portable ZIP and the installer

`tools\installer\Build-MediaManglersRelease.ps1` turns the packaged folder above into both Windows editions (installer plan, Stage 6). It runs the Workbench build itself (or reuses `dist\` built from the same commit with `-SkipWorkbenchBuild`), copies that one folder to a stage folder, and makes from it:

- the build-only file list (the SHA-256 of every file; never shipped);
- the portable ZIP, read back and checked member by member against that list;
- the per-user installer, compiled by Inno Setup 7.1.1 from `tools\installer\MediaManglers.iss`. Inno's own compile manifest must match the build-only list, which proves the installer holds exactly the files that were scanned;
- `SHA256SUMS.txt`, written last, from the exact files in `upload\`, then every file read again and confirmed.

The privacy check runs over the stage folder and the ZIP in its ZIP contents mode (`--zip-contents`, see `tools\privacy\README.md`), and over the installer script as it is compiled. The two signing steps are in place and switched off (`-Sign` stops with a plain message until a signing certificate exists).

Inno Setup is pinned in `tools\installer\build-tools.lock.json`: the installer's SHA-256, and the SHA-256 of every compiler file the build uses. The build never installs it. Unpack the pinned installer in Inno's own portable mode (`/PORTABLE=1`, which writes no uninstaller, registry entries or shortcuts), on a throwaway PC or in Windows Sandbox, and pass that folder with `-InnoSetupDir`:

```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\installer\Build-MediaManglersRelease.ps1 -InnoSetupDir <folder> -ValidationLabel <label-with-no-spaces>
```

A tree with changes is refused unless `-AllowDirty` is given. A build that is not for public release (a FFmpeg publish blocker in `components.lock.json`, a DIRTY tree, a test build stamped with another version by `-TestVersion`, or a clean build marked for testing only by `-TestOnly`) says "Test build - not for public release" in the installer's title and in both file names. The build publishes nothing; the release steps, the hand test and the pre-publish privacy check come after it.

## What the package redistributes (138)

The package hands out third-party binaries, so their notices travel with it:

- Qt for Python (PySide6/Shiboken) and the Qt libraries and plugins it carries, under the LGPL-3.0;
- the FFmpeg libraries inside Qt Multimedia (`avcodec`, `avformat`, `avutil`, `swresample`, `swscale`), which the built-in player uses, under the LGPL-2.1 or later. These are not the `ffmpeg.exe`/`ffprobe.exe` programs the reviews use, which are the separate GPL build in `runtime\ffmpeg`;
- the Python runtime, the Mesa software OpenGL that Qt ships, and the PyInstaller bootloader;
- in `runtime`: FFmpeg 8.1 (GPL-3.0-or-later), Python 3.12.10, the Microsoft C++ runtime, openai-whisper and truststore;
- in the installer edition only: Inno Setup's Setup and uninstaller (the Inno Setup License, `licenses\InnoSetup-LICENSE.txt`).

`THIRD_PARTY_NOTICES.txt` names each one with its version, licence, licence text and source, and says how a recipient replaces the LGPL libraries: the one-folder layout keeps every Qt and FFmpeg library a separate file under `_internal\PySide6` and `_internal\shiboken6`. The licence texts are copied into the package's `licenses` folder from `licenses\` in the repository, plus the Python runtime's `LICENSE.txt` and PyInstaller's `COPYING.txt` from the build runtime. The build fails if a text or a notice entry is missing, if the notice does not name the bundled PySide6 version, or if the package ships an FFmpeg library the notice does not list.

The spec leaves two things out: Qt Virtual Keyboard, which Qt offers only under the GPL-3.0 and the Workbench does not use, and Qt's OpenSSL TLS backend, which would ship whatever OpenSSL the build PC has on PATH. When PySide6 is upgraded, update the versions in `THIRD_PARTY_NOTICES.txt` in the same change.
