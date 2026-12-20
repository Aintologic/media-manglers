# Find my bug reports on Windows: same results as the frozen reference?

Cross-platform plan, first step of the order approved on 19 December 2026. The question: on Windows, with Windows
PowerShell 5.1 (the one the Workbench starts on Windows), does the "Find my bug reports" package still match the
frozen reference in `tests/fixtures/workflow3/`, from both the PowerShell version and the new Python version? No
product code was changed and the reference was not frozen again.

## The answer in plain words

Yes, the two versions make the same package on Windows. On this computer the PowerShell 5.1 package and the Python
package are identical: all 109 files in the same places, with the same content, and 0 differences between them.
Against the frozen reference (made on Linux), the comparison tool reports 148 differences for each version, but
every one of them is the comparison tool itself, not the product: 145 are paths written with Windows backslashes
(`\`) where the Linux reference has forward slashes (`/`), and 3 are the size of the synthetic recordings, which a
newer FFmpeg makes 16,732 bytes larger. With those two allowed for, both versions match the reference exactly. The
known difference between PowerShell 5.1 and 7 (how the saved voice-detection time is read) is real, but this
comparison never reaches it, and the Python version already behaves like 5.1.

Windows is **not yet ready to switch** from the PowerShell version to the Python version for this workflow. The
package itself is ready, but three things must happen first: the comparison tool must learn the two Windows
allowances below so that it says SAME on Windows and its test passes; the Workbench must be connected to the Python
job (ticket-path item 1 in `2026-12-18-wave1-progress.md`); and one run on a real recording with real Whisper must
be checked, because this comparison uses stand-in transcripts and checks pictures, sound and video by their presence
only.

## Machine, commit, versions

| | |
|---|---|
| Computer | Windows 11 Pro (build 26300), the operator's main Windows PC; a fresh clone, no other checkout touched |
| Branch and commit | `claude/mm-cross-platform-wave1` at `ac53f1f`, the commit the audit reviewed (the branch had not moved) |
| Windows PowerShell | 5.1.26100.10248, Desktop edition (passed to the tool explicitly with `--pwsh`) |
| PowerShell 7 | 7.6.11 is also installed; the tool would prefer it, which is why 5.1 was passed by path |
| Python | The project's own build-only Python 3.12.10, set up by the documented first build, with pytest 9.1.1 and numpy 2.5.3 |
| FFmpeg, FFprobe | 8.1 (gyan.dev full build), from WinGet; the reference was made with FFmpeg 6.1 |
| The reference | Made on Ubuntu 24.04 with PowerShell 7.4.6, Python 3.12, FFmpeg 6.1 |
| Long paths | Windows long-path support is off; the longest file a run wrote was 218 characters, inside the limit |

## The runs

All work output went to the clone's `AREA51/TEMP/workflow3-reference` (the tool's default).

| Run | Command (from the repository root) | Verdict |
|---|---|---|
| PowerShell 5.1, first | `workflow3_reference.py compare tests/fixtures/workflow3/reference-summary.json --engine powershell --pwsh <Windows PowerShell 5.1>` | 148 differences (38 s) |
| PowerShell 5.1, second | the same | 148 differences, the same lines |
| Python, first | `workflow3_reference.py compare tests/fixtures/workflow3/reference-summary.json --engine python` | 148 differences (11 s) |
| Python, second | the same | 148 differences, the same lines |
| The test file | `pytest tests/test_find_bug_reports_python.py -v` | 11 passed, 1 failed: `test_the_package_matches_the_powershell_versions_file_by_file`, on the same differences (its check that the same files are in the same places passed) |
| Extra check | the tool's own `summarise` on the first PowerShell and Python packages, compared with each other, then with the reference after folding `\` to `/` and treating `source_size` as varying | PowerShell 5.1 vs Python: **0**. Each vs the reference: **0** |

All four comparison runs printed exactly the same 148 lines, so the result repeats and does not depend on which
version made the package. The tool stops listing at 200 differences; 148 is below that, so nothing was cut off.

## The differences, grouped

### a. The Python version behaves differently on Windows

None. The Python package is identical to the PowerShell 5.1 package made on the same computer from the same
recordings.

### b. Windows PowerShell 5.1 behaves differently from PowerShell 7.4

None in this comparison. One known difference was checked directly and is real, but a fresh run never reaches it:

- **The saved voice-detection time.** `Read-MMSavedVoiceDetection` in `Video Mangler.ps1` (the comparison at line
  3826) reuses a saved voice result only when `[string]$saved.source_modified_utc` equals the recording's
  `LastWriteTimeUtc.ToString("o")`. Read from a voice file this run wrote, PowerShell 5.1 gives a string,
  `2026-12-20T04:32:14.7409906Z`, which equals the file time, so the result is reused. PowerShell 7.6 turns the same
  value into a date, which becomes `12/20/2026 04:32:14` as text, so it never matches and the voice check always
  runs again. Neither the reference run nor this one reuses a saved result (each starts with an empty package), so
  the summary does not show it.
- **Which side is right:** 5.1, which reuses the result as intended. The Workbench starts Windows PowerShell 5.1 on
  Windows, and the Python version compares the time as text (`find_bug_reports.py` line 1135), the 5.1 way.
- **Smallest fix (PowerShell 7 only, not urgent):** in `Read-MMSavedVoiceDetection`, when the saved time comes back
  as a date, turn it back into the same round-trip text before comparing. No change is needed for Windows.

### c. A Windows-only quirk of the comparison tool

All 148 differences are here.

1. **Backslashes in paths (145 differences).** Inside JSON and Markdown files the package writes full paths, which
   the tool replaces with `<PACKAGE>`, `<RECORDINGS>` or `<RUN>`, but it leaves the rest of the path as written. On
   Windows that rest uses `\`, on Linux `/`. Example, `CANDIDATE_TICKETS.json`, `candidates[0].source_path`: this run
   `<RECORDINGS>\a-session.mkv`, the reference `<RECORDINGS>/a-session.mkv`. Both versions write Windows paths on
   Windows, which is correct product behaviour. Files affected: `CANDIDATE_TICKETS.json`, `EVIDENCE_QUALITY_REPORT.md`
   (the three "Audio path" lines), `WORKFLOW3_STAGE_MANIFEST.json`, `artifacts/narration/plan.json`, the three
   `evidence_items/ticket-00N/metadata.json`, `manifest.json`, both `full_transcript.json`, and the three
   `*.voice.json` (`detection.source_path`).
   **Smallest fix:** in `workflow3_reference.py`, after a folder is replaced by its placeholder, write the rest of
   that path with `/`, as the file places already are (`as_posix`).
2. **The recordings' size (3 differences).** `transcript/sources/<letter>-session-<id>.voice.json`, `source_size`:
   this run 2,889,312, 2,889,446 and 2,889,315 bytes; the reference 2,872,580, 2,872,714 and 2,872,583. Every
   recording is 16,732 bytes larger, the same amount for all three. The recordings are made by FFmpeg on each
   computer, and FFmpeg 8.1 writes the same synthetic MKV slightly larger than FFmpeg 6.1 did (most likely container
   overhead; the extra check found nothing else different). The tool already treats `source_size_bytes` and the other sizes as
   varying, but not this key.
   **Smallest fix:** add `source_size` to the tool's list of values that vary between runs (`_VOLATILE_KEYS`).

Path length, line endings and file encoding caused no differences: the longest path written was 218 characters, the
tool already reads CRLF and UTF-8 with or without a byte-order mark, and Windows PowerShell 5.1's JSON matched.

## What this comparison could not check

- Real Whisper: transcripts are stand-in words, so speech recognition and its timing are not compared.
- Pictures, sound and video files, and the run log, are compared by their presence only, not by content.
- Reusing a saved voice result on a second run of the same package (see b), Continue, Full Review's transcript reuse,
  and a skip pressed after transcription: none of these is in the reference.
- The Workbench: it still starts the PowerShell version; this compared the two engines directly.

## Next

1. Make the two comparison-tool fixes in group c, then run both comparisons on Windows again; both should say SAME
   and the test file should pass on Windows. That is a tool change, not a product change, and the reference does not
   need freezing again.
2. Connect the Python job to the Workbench (ticket-path item 1).
3. Run Find my bug reports once on a real recording with real Whisper through both versions and compare.
