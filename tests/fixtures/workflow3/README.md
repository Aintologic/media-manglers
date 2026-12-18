# Find my bug reports: frozen reference output

`reference-summary.json` is what the PowerShell version of Find my bug reports (Workflow 3,
`Invoke-CodexEvidencePackageBatch` in `Video Mangler.ps1`) makes from three synthetic recordings, in the form
two runs can be compared by. It was frozen before any of the workflow moved to Python (cross-platform plan,
item A1): the Python version must make the same package, and `tools/validation/workflow3_reference.py compare`
lists every place where it does not.

- The recordings are synthetic: FFmpeg's test picture, seeded noise on Track 1 (a game mix), a tone one second
  in four on Track 2 (a push-to-talk microphone) and digital silence on Track 3. Nobody's recording is used.
- Whisper is stood in for with fixed words (`standin_segments` in `tools/validation/workflow3_reference.py`),
  and voice detection's probe hears the shared voice-track tests' words on Track 2.
- Every file's place is kept, and every text and JSON file's content, with what differs between runs
  (folders, times, file sizes, signature hashes, the hash in each recording's id) replaced by placeholders.
  Pictures, sound and video files are compared by their presence only, and so is the run log.

Made on Ubuntu 24.04 with PowerShell 7.4.6, Python 3.12, FFmpeg 6.1 at the start of the cross-platform plan's
first wave. Two PowerShell runs give the same summary. To make it again (any system with PowerShell):

```
python tools/validation/workflow3_reference.py freeze --engine powershell --out tests/fixtures/workflow3/reference-summary.json
```

Freeze it again only when the PowerShell version's output is meant to change, and say so in the commit.
