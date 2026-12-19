# Cross-platform redesign, first build wave: where it stands

Branch `claude/mm-cross-platform-wave1`, cut from the inventory branch. Item letters and numbers are the ones in
`docs/plan/2026-12-18-windows-only-inventory.md`. Nothing here is merged; the Workbench still runs the PowerShell
backend on every system.

## Done

| Item | What changed | Proof |
|---|---|---|
| B1 | One Workbench at a time on macOS and Linux: `flock` lock files in a private folder (`app_locks.py::lock_folder`). Windows unchanged. | `tests/test_app_locks_posix.py` (12); three `tests/test_new_file_steps.py` lock tests that failed on Linux now pass. The full test run found that the lock folder could differ between the Workbench and a helper; it now comes from `TMPDIR`, which every process of the user shares. |
| D4 | The portable hand-off and the error text strip macOS and Linux paths (`/Users`, `/home`, `/Volumes`, `/media`, `/run/media`, `/mnt`, the temporary folders, this computer's own home), as they already stripped Windows ones (`core/local_paths.py`). | `tests/test_portable_privacy_posix.py` (13); 8 of them fail on the old code. Four existing tests whose portable ZIP the privacy check refused to build on Linux now pass. |
| D1 | Settings and local data follow `user_folders` on macOS and Linux. | `tests/test_app_folders_posix.py` |
| D2 | The app's own FFmpeg and Python are found under their macOS and Linux names. | `tests/test_app_folders_posix.py` |
| F1 | Replacing the Inbox ledger with a backup is one safe step on macOS and Linux (hard link, then `os.replace`; a copy on drives without hard links). | `tests/test_replace_file_posix.py` (7); 4 fail on the old code. |
| A1, first workflow | Find my bug reports runs in Python: `media_manglers/workflows/find_bug_reports.py`, command `find-bug-reports`, versioned job. | Its package matches the PowerShell version's in all 109 files on three synthetic recordings, and its result matches key for key (`tests/test_find_bug_reports_python.py`). |
| B3 | Stop in the Workbench, a stalled read and a stopped readiness check end the program and everything it started on macOS and Linux (`core/process_tree.py::stop_tree`). Windows keeps `taskkill /T`. | `tests/test_process_tree_posix.py`; the three stop tests fail on the old code. |
| B4 | Pause in the Python Find my bug reports holds the step's running programs (its tool, the review video made alongside and, run as the `find-bug-reports` command, Whisper) and Resume lets them go on, as `Wait-MMWhilePaused` does. A read is not called stalled for the time it was paused. | `tests/test_find_bug_reports_pause_posix.py` (8); 7 fail on the old code. |
| B7 | The memory a Whisper model needs is known on a Mac (`process_tree.memory_mb`); Linux still reads `/proc/meminfo` first. | `tests/test_process_tree_posix.py`; fails on the old code. |

The PowerShell reference: `tools/validation/workflow3_reference.py freeze --engine powershell` ran the real
`Invoke-CodexEvidencePackageBatch` under PowerShell 7.4 on Ubuntu 24.04 with a stand-in Whisper, and saved a
normalised summary in `tests/fixtures/workflow3/`. `compare --engine python` checks the Python version against it.

## Test suite on Ubuntu 24.04, before and after

Both runs used a clean checkout with no `AREA51` folder, `pytest -n 4 --dist loadscope`.

| | Failed | Passed | Skipped |
|---|---|---|---|
| Before (`f979dc4`) | 296 | 2891 | 139 |
| After (this wave) | 288 | 2949 | 139 |

Test by test: 7 tests that failed now pass (3 lock tests, 4 portable ZIP tests), no test that passed now fails, and
all 52 new tests pass. The failures left need Windows or PowerShell and failed before this wave as well.

## Left on the ticket path

1. **Run Find my bug reports from the Workbench on macOS and Linux.** `bug_reports.py::build_command` still builds
   a PowerShell command. The Python job needs the script's own steps around the batch as well: the Whisper probe and
   GPU choice, the spelling words, the run metadata (target project, application version and the rest), the output
   folder, and exit code 2 when a recording gave no transcript. Windows keeps PowerShell until a Windows run of the
   reference matches too.
2. **What the Python version refuses for now:** Continue (`EvidenceResumeRoot`), Full Review's transcript reuse, and
   a skip pressed after a recording's transcription. Each needs its own reference run.
3. **Whisper timing.** The PowerShell version plans a time budget for Whisper (`whisper-plan`, calibration) and
   stops a run that overruns it. The Python version calls Whisper with no budget yet.
4. **Review Media Inbox** (the second workflow): not started. Freeze a reference run first, as for Workflow 3.
5. **S items still open on the ticket path:** A2, A3, E2, F5, G3, I3.
6. **psutil in the Mac and Linux packages.** Stop, pause and memory use `psutil` (BSD-3-Clause), declared in
   `pyproject.toml` for macOS and Linux only (decided on 18 December). When the Mac and Linux packages are built,
   they must ship it and credit it in their third-party notices. The Windows package is unchanged and does not
   ship it. Without it, stop and pause fall back to the program's own process group, and the Mac's memory is
   unknown again.

## Found on the way

- Under PowerShell 7, `Read-MMSavedVoiceDetection` never reuses a saved voice result, because PowerShell 7 reads
  the saved time as a date. Windows PowerShell 5.1, which Windows uses, reads it as text. The Python version
  compares it as text.
- Review videos and clips try NVIDIA encoding first and fall back to `libx264`. On a Mac that means two failed
  attempts before the one that works; VideoToolbox is a later item.
- Tests that need PowerShell, Windows file holding or Windows paths fail on Linux before and after this wave (the
  baseline run lists them).
