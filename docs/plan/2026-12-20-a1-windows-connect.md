# Round A1 on Windows: the Workbench runs the new Find my bug reports

Branch `claude/mm-a1-windows-connect`, cut from `claude/mm-cross-platform-wave1` at `ffeb35c` (the tip had not
moved). Direction of 19 December 2026: the first version (31 March 2027) is Windows only, so this round connects
the Python version on Windows, adds no Windows-only code, and does no Mac or Linux work beyond keeping the existing
tests passing. Nothing here is merged.

## In plain words

On Windows, "Find my bug reports" in the Workbench now runs the new (Python) version. The page says so in one line
under the title: "This run uses the new version of Find my bug reports." It makes the same package as the previous
(PowerShell) version: on the comparison tool's synthetic recordings, and on the exact jobs the Workbench sent during
the visible check, the two versions' packages had 0 differences (when the whole PowerShell script runs, it also
leaves its own start-up log in the package; see "Real Whisper"). Progress, Pause, Resume, Stop, the result and
History all work through the window.

The previous version is still there as a backup. It runs only in two cases, and the page then says which and why:

- The job needs something the new version cannot do yet: **Continue** a stopped package, or reuse a **Full Review
  transcript**.
- The operator turned on **"Use the previous version of Find my bug reports"** in Settings > Advanced / Diagnostics.

The version is chosen once, before the job starts. A failed run of the new version is never run again on the
previous one by itself, and the two versions never write into the same package. A **skip pressed after a
recording's transcript was written** cannot be known before the job starts, so the new version does not switch: it
removes that recording's files, stops before writing the package, and says in plain words how to go on (run again
without it, or turn on the setting).

What this round did not check: real Whisper on a real recording with real speech (the synthetic recordings have
noise where the narration would be; see "Real Whisper" below), and Mac or Linux.

## What changed

| Area | What changed | Where | Tests |
|---|---|---|---|
| Comparison tool | After a folder is replaced by its placeholder, the rest of the path is written with `/`; the recording size (`source_size`) is a value that varies between runs. The reference was not frozen again. | `tools/validation/workflow3_reference.py` | Both compare runs on Windows say SAME; `tests/test_find_bug_reports_python.py` 12 of 12 |
| Which version runs | `choose_backend` picks the version once, in this order: a stopped package the new version made is never continued (Start fresh instead); the setting runs the previous version; Continue and Full Review transcript reuse run the previous version; otherwise the new one. | `src/media_manglers_workbench/bug_reports_backend.py`, `bug_reports.py::build_command` | `tests/test_bug_reports_backend.py` |
| The page says which | One muted line under the title, set when the job starts, with the reason when it is the previous version. | `bug_reports.py` | `PageTests` in `tests/test_bug_reports_backend.py` |
| The setting | "Use the previous version of Find my bug reports" on Settings > Advanced / Diagnostics, off by default, saved with Save settings, takes effect at the next run. | `app.py`, `settings.py` | `test_the_setting_is_on_the_advanced_tab_and_is_saved` |
| The job the new version is given | What `Video Mangler.ps1` works out around its batch: the Whisper device (Auto, CPU or GPU, after the same probe and with the same messages), the spelling words, the run details (target project, application version and the rest of `-RunMetadata`), the output folder (`bug-reports\<date_time>`), the racing profile's defaults, the local config's evidence settings (only read), and low priority for the processor as `-LowPriority` does. Written beside the package as `find-bug-reports-request.json` and run as `media_manglers find-bug-reports` with the Python that has Whisper. | `bug_reports_backend.py::python_job`, `python_command`; `find_bug_reports.py` | `PythonJobTests`, `PythonCommandTests`, `WhisperDeviceTests` |
| Progress and history | The new version prints the plain lines and progress records the page already reads from the previous version, so progress, per-recording status, the result and History need no new page code. | `find_bug_reports.py` | `ConsoleLineTests`, the page tests |
| Whisper time limit | The previous version's time budget, in Python: the plan written to the run log, the short calibration (once per recording per run), the hard budget and the stall watchdog, the switch from the graphics card to the processor, and heartbeats. Overrunning stops Whisper and every program it started, with the previous version's words ("... hard runtime budget exceeded after ..."). Time spent paused never counts. | `src/media_manglers/workflows/whisper_budget.py` | `tests/test_whisper_budget.py` |
| Partial runs | A run where some recordings gave no transcript ends with exit code 2 and the previous version's error line naming them. The page shows "completed with problems", keeps the package and the good results, and names the failed recordings. | `find_bug_reports.py::partial_run_line`; the page's existing exit-code-2 handling | `test_a_partial_run_of_the_new_version_keeps_the_package_and_names_the_failed_recordings`, `ConsoleLineTests` |
| Stop | The existing Windows stop (`taskkill /T`) ends the job and the Whisper it started. A stopped package of the new version is not offered for Continue; the next run makes a new package and the stopped one stays where it is. | runner unchanged; `bug_reports.py` | `StopTests` (starts a real job with a child program and stops it), `test_a_stopped_run_of_the_new_version_is_not_offered_for_continue` |
| Pause | The new version reads the same run-control file. On Windows it cannot hold a running program without `psutil`, which the Windows package does not ship (decided 18 December), so Pause takes effect at the next waiting point: before each step, between Whisper's 30-second windows, and (added after the visible check) before each recording's audio snippets, each narration clip and each review video, as `Wait-MMWhilePaused` does. A review video being made alongside is stopped and made again later. | `find_bug_reports.py::checkpoint`, `pause_point`; `whisper_local.py::hold_between_windows` | `PauseTests` |
| A file another program holds | Every file the new version writes, replaces, moves or deletes waits a short, bounded time for another program (an antivirus scan, the search indexer), then succeeds, or stops with a message naming that program. A scratch file still held is left, named in the run log, and the run goes on. Nothing advises closing the program. | `find_bug_reports.py` (`_write_text`, `_append`, `_remove`, `_move`), `bug_reports_backend.py` (the request file), through `core/safe_write.py` | `FileHoldTests`, each with a second program holding the file (`tests/outside_holder.py`) |

The tests that expected the PowerShell command now read the job the new version is given (`ScriptedBackend` reads
the request file). Tests of Continue turn the setting on first, because Continue belongs to the previous version.

## How it was checked

All on the operator's main Windows PC (Windows 11 Pro), a fresh clone, Windows PowerShell 5.1, FFmpeg 8.1, the
project's build-only Python 3.12.10. No other checkout was touched and none of the operator's recordings was used.

### Test suite, test by test

`tools\validation\run_tests_parallel.py`, before any change and after.

| | Tests | Passed | Failed | Skipped |
|---|---|---|---|---|
| Before (`ffeb35c`) | 3,375 | 3,276 | 21 | 78 |
| After, first run | 3,434 | 3,334 | 22 | 78 |
| After, final run | 3,437 | 3,338 | 21 | 78 |

- The 62 new tests all pass.
- Fixed by this round: `test_the_package_matches_the_powershell_versions_file_by_file` (the comparison tool's
  Windows allowances).
- Failures that were there before and are unchanged (20): `tests/test_review_inbox_relocation.py` (8, plus 9
  subtests: they need Windows long-path support, which is off on this PC), `tests/test_first_launch_setup.py`
  `DownloaderTests` (2: no `truststore` in the build Python), and one subtest of `tests/test_user_folders.py`.
- The first run after the changes had two new failures. `test_no_protection_advice` caught a message of this round
  that advised closing the program that held a file; the message now only names it. A test in
  `tests/test_workbench_ai_video_editor.py` failed once with "Access is denied" on its scratch database and passed on
  its own and in its file; the checkout sat in a folder that real-time scanning covers, so a scan holding the file
  is the likely cause (not proven). It passed in the final run.
- The final run had one failure that is not in the baseline: `tests/test_safe_write.py`
  `test_a_file_held_for_longer_than_the_wait_is_left_as_it_was_and_the_holder_is_named`, because Windows did not
  say which program held the file. Neither that test nor `core/safe_write.py` changed in this round, the run
  overlapped the real-Whisper check, and on its own the file passes 14 of 14 and the test 3 of 3. So no test that
  passed before fails because of this round.

### The comparison tool

| Run | Verdict |
|---|---|
| `workflow3_reference.py compare tests/fixtures/workflow3/reference-summary.json --engine python` | SAME (run three times over the round) |
| the same with `--engine powershell --pwsh <Windows PowerShell 5.1>` | SAME (three times) |
| `pytest tests/test_find_bug_reports_python.py` | 12 passed |

### Through the window

The Workbench ran from source with its own settings folder, on the comparison tool's synthetic recordings (three
20-second recordings with a narration track), with a stand-in for Whisper that gives the comparison tool's words.
Each Workbench job was then run through the previous version, with exactly the same job and fresh copies of the same
recordings, and the two packages were compared with the comparison tool's summary.

| Run | What the page showed | Same job, previous version |
|---|---|---|
| Small picture (64×48), racing profile | "This run uses the new version", progress, per-recording Done; then the package check failed (see Found, a and b) | The same failure; 92 files each, 0 differences |
| Triple-screen size (5760×1080) | A green "Done. Your narration from 3 of 3 recordings is ready", 3 moments, 12 screenshots with panels, 3 clips, 3 review videos; History "succeeded" | not run for this one |
| The same, paused twice | "Paused. Your PC is free" held 12 seconds during transcription and 10 seconds during the last steps; Resume carried on; green result; History "succeeded" | 173 files each, 0 differences |

The first press of Pause during the last steps, before the fix, said "Paused" but the run went on to the end; that
is how the waiting points for audio snippets, clips and review videos were found and added.

### Real Whisper

One more pair of runs through the window used real Whisper (`base.en`, already on the PC, nothing downloaded) on
the same three triple-screen synthetic recordings: once with the new version, then once with "Use the previous
version" turned on. The synthetic narration track is noise, not speech, so this checks the path, not the words.

- The new version probed Whisper, chose the graphics card ("Loading Whisper model 'base.en' on cuda"), wrote the
  time-limit plan and heartbeats, and finished in about 55 seconds. The previous version took about 2 minutes.
- Both found no speech and said so the same way: "No narration was found in these recordings, so there is nothing
  to hand to your AI agent.", with nothing marked as done in the library. History lists both as "succeeded".
- The page said "This run uses the previous version of Find my bug reports, because you turned on “Use the previous
  version of Find my bug reports” in Settings > Advanced / Diagnostics." for the second run.
- The time-limit lines in the two run logs are the same, word for word: the plan ("estimated duration 30s; hard
  runtime budget ..."), the calibration decision and the heartbeat.
- The packages: 77 files from the new version, 78 from the previous one, and the only difference is
  `_script_bootstrap.log`, the PowerShell script's own start-up log. Nothing in the Workbench or the package reads
  it; the new version writes the same start-up facts (engine, Whisper path) at the top of its run log. Only
  `tools/validation/PackagedRunWatchdog.ps1` looks for it.

## What still runs the previous version, and why

| Case | Why | What the page says |
|---|---|---|
| Continue a stopped package | The new version cannot continue a package yet; that needs its own reference run. | "This run uses the previous version of Find my bug reports, because it continues a stopped package, which only the previous version can do so far." |
| Reuse a Full Review transcript | The same. | "... because it reuses a Full Review transcript, which only the previous version can do so far." |
| The setting is on | The operator asked for it. | "... because you turned on “Use the previous version of Find my bug reports” in Settings > Advanced / Diagnostics." |
| A skip after transcription | Not routed: it happens after the start. The new version stops safely and says how to go on. `choose_backend` already takes a `late_skip` flag for a later round that can know it in advance. | The run's error line, starting "You skipped ... after its transcript was written." |

A stopped package that the new version made is never handed to the previous version; the page offers a new package
instead.

## Try it with one of your own recordings

1. Start the Workbench from this branch. From the repository root, after the first build in `tools/gui/README.md`:

   ```
   AREA51\TEMP\workbench-build\python-3.12.10-embed-amd64\python.exe -c "import sys; sys.path.insert(0, 'src'); from media_manglers_workbench.__main__ import main; raise SystemExit(main(['--start-page', 'Find Bug Reports']))"
   ```

   It uses your normal settings, library and Whisper set-up.
2. On the Find my bug reports page, press **Add recordings…**, choose one recording where you talked about a bug,
   and press **Find bug reports**.
3. You should see, under the title: "This run uses the new version of Find my bug reports." The progress bar, the
   recording's status and Pause, Resume and Stop work as before. Pause can take a moment to hold while Whisper
   finishes its current 30-second piece.
4. At the end the page says, in green, "Done. Your narration from 1 of 1 recordings is ready for your AI agent.",
   lists the moments it found and shows the package folder. History lists the run as "succeeded".
5. The package is in your output folder, under `bug-reports\<date and time>\codex-evidence-package`. Open package
   folder and Open log go straight there.
6. To go back to the previous version: Settings > Advanced / Diagnostics, tick "Use the previous version of Find my
   bug reports", press Save settings. The next run says "This run uses the previous version of Find my bug reports,
   because you turned on ..." Untick it and save to return to the new version.

If the page ends with an orange "Done" and the log says the package check failed, see Found, a and b: it is not the
new version, the previous one does the same.

## Found on the way

a. **Panel crops "Auto" on a recording that is not exactly 5760×1080 fails the package check, in both versions.**
   Auto crops panels only from a three-screen 5760×1080 picture; on any other size the panels are "not applicable",
   and the package check counts them as missing, so the run stops with "Evidence package integrity failed". The
   racing profile ("iRacing Ticket Evidence - Balanced") sets Auto. Real triple-screen recordings pass.
b. **After a failed package check the page still says "Done" (in orange) and marks the recordings as done in the
   library**, so Add newest leaves them out next time; History says "completed with problems". The page's summary
   reads the package's manifest and never its status file (`PACKAGE_STATUS.json`, status `failed_integrity`). Both
   versions. Worth fixing before the ticket screens and delivery build on that result.
c. **Where the package is written changes its file names when Windows long paths are off**: a longer output folder
   switches a package to shortened names. Both versions; compare packages from folders of the same length.
d. **A frame asked for in the last second of a one-frame-per-second test recording could not be made**, which
   failed the package check once. Seen only on a synthetic recording with very few frames; not compared with the
   previous version.
e. Fixed in this round: Pause during the last steps did not hold on Windows (see "Through the window").
f. **`python tools/privacy/privacy_check.py` with no subcommand stops with an error** (`'Namespace' object has no
   attribute 'include_untracked'`), although its README gives that command. `privacy_check.py tree` and
   `privacy_check.py range BASE..HEAD` work; this round's check used them.

## For the next rounds (Windows first)

- **Continue in the new version:** the new version marks its packages ("Engine: Python" near the top of the run
  log), and `choose_backend` refuses to let the previous version continue one. When Continue is ported, allow it
  for the new version's own packages only.
- **Full Review transcript reuse and the late skip:** each needs its own reference run. The late skip's stop and
  clean-up are in `find_bug_reports.py` (`LATE_SKIP_STOP`).
- **Pause on Windows** holds at the waiting points, not at once, because nothing can hold a running program without
  `psutil` or new Windows-only code. If an instant pause matters, that is a decision for the operator.
- **Review Media Inbox:** freeze a reference run first; the comparison tool's two Windows allowances apply to it too.
- **Ticket screens and ticket delivery:** build on the result only after b is fixed, so a failed package is never
  offered for delivery.
