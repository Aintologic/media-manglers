"""A review whose transcript cannot be made still finishes its package, as Partial (Wave I-C hand-test fixes).

In the hand test the transcript stopped (the Whisper model did not fit in memory) and the whole review failed, so
the proxy video, the frames and the AI review ZIP that were already made were never packaged. The backend now catches
a failed Transcript phase, writes ``transcript/TRANSCRIPT_MISSING.txt`` saying why, finishes everything else, marks
the package PARTIAL_SUCCESS, and tells the Workbench with an ``MM_TRANSCRIPT_MISSING_V1`` line.

The two small functions run for real in Windows PowerShell; the wiring inside Process-Video is checked in the
script's text, because a whole review needs a recording, FFmpeg and Whisper.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "Video Mangler.ps1"


def _function_body(text: str, name: str) -> str:
    start = text.index(f"function {name} {{")
    following = re.search(r"\r?\nfunction [A-Za-z0-9-]+ \{", text[start + 10:])
    return text[start: start + 10 + following.start()] if following else text[start:]


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell is needed")
class TranscriptMissingFunctionTests(unittest.TestCase):
    FUNCTIONS = ("Get-MMTranscriptFailureReason", "Write-MMTranscriptMissingNote", "Ensure-Directory")

    def _run(self, body: str) -> dict:
        with tempfile.TemporaryDirectory() as temp:
            names = ",".join(f"'{name}'" for name in self.FUNCTIONS)
            source = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                $tokens = $null; $parseErrors = $null
                $ast = [System.Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', [ref]$tokens, [ref]$parseErrors)
                $wanted = @({names})
                foreach ($node in $ast.FindAll({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $wanted -contains $n.Name }}, $true)) {{
                    Invoke-Expression $node.Extent.Text
                }}
                function Write-Log {{ }}
                $Temp = '{temp}'
                {body}
                """
            ).strip()
            harness = Path(temp) / "harness.ps1"
            harness.write_text(source, encoding="utf-8")
            process = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return json.loads(process.stdout.strip().splitlines()[-1])

    def test_the_reason_is_the_helper_s_own_words_without_the_backend_s_wrapper(self) -> None:
        result = self._run(
            """
            [ordered]@{
                wrapped = Get-MMTranscriptFailureReason -Message 'The Whisper helper failed: The transcript could not be made: the Whisper model medium needs about 8.7 GB of free memory.'
                twice = Get-MMTranscriptFailureReason -Message 'The Whisper helper failed: The Whisper helper failed: Out of memory.'
                plain = Get-MMTranscriptFailureReason -Message 'The transcript could not be made for any audio track. No sound.'
                empty = Get-MMTranscriptFailureReason -Message '   '
            } | ConvertTo-Json -Compress
            """
        )
        self.assertEqual(result["wrapped"], "The transcript could not be made: the Whisper model medium needs about "
                                            "8.7 GB of free memory.")
        self.assertEqual(result["twice"], "Out of memory.")
        self.assertEqual(result["plain"], "The transcript could not be made for any audio track. No sound.")
        self.assertEqual(result["empty"], "The transcript could not be made, and the speech-recognition helper gave no "
                                          "reason.")

    def test_the_note_says_the_transcript_is_missing_why_and_what_was_still_made(self) -> None:
        result = self._run(
            """
            $folder = Join-Path $Temp 'package\\transcript'
            $path = Write-MMTranscriptMissingNote -TranscriptFolder $folder -Reason 'The model did not fit.' -ModelName 'medium'
            [ordered]@{ path = $path; name = (Split-Path -Leaf $path); text = [IO.File]::ReadAllText($path) } | ConvertTo-Json -Compress
            """
        )
        self.assertEqual(result["name"], "TRANSCRIPT_MISSING.txt")
        text = result["text"]
        self.assertTrue(text.startswith("This review package has no transcript.\r\n"), text)
        self.assertIn("Why: The model did not fit.", text)
        self.assertIn("Everything else was made: the review video, the frames, the audio and this package.", text)
        self.assertIn("Whisper model used: medium", text)


class TranscriptMissingWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_text(encoding="utf-8")
        cls.process_video = _function_body(cls.text, "Process-Video")

    def test_a_failed_transcript_phase_is_caught_and_a_skip_still_stops_the_recording(self) -> None:
        region = self.process_video[self.process_video.index("$transcriptResult = Invoke-PhaseAction"):]
        # The phase's own script block has catch blocks of its own; the one wanted is the last before the mode is set.
        region = region[:region.index("$whisperMode = \"FAILED\"")]
        catch = region[region.rindex("catch {"):]
        self.assertTrue(catch.split("\n", 2)[1].strip().startswith(
            "if ((Test-MMSkipException $_) -or $script:MMSkipRequested) {"), catch[:200])
        self.assertLess(catch.index("throw"), catch.index("Get-MMTranscriptFailureReason"))
        self.assertIn("Write-MMTranscriptMissingNote -TranscriptFolder $transcriptFolder", catch)
        self.assertIn("Remove-Item -LiteralPath $unfinishedTranscriptPath", catch)
        self.assertIn('Write-Host ("MM_TRANSCRIPT_MISSING_V1 "', catch)

    def test_the_package_is_partial_and_the_run_does_not_fail(self) -> None:
        status = self.process_video[self.process_video.index('$packageStatus = "SUCCESS"'):]
        status = status[:status.index("$shouldFailRun = $false") + 30]
        self.assertIn('$packageStatus = "PARTIAL_SUCCESS"', status)
        self.assertIn("TranscriptMissingReason = [string]$transcriptMissingReason", self.process_video)

    def test_every_track_failing_says_the_first_track_s_reason(self) -> None:
        self.assertIn('throw ("The transcript could not be made for any audio track. {0}" -f $firstTrackReason)',
                      self.process_video)

    def test_the_ticket_evidence_does_not_run_whisper_again_for_a_missing_transcript(self) -> None:
        loop = self.text[self.text.index("$fullReviewEvidenceWhisperModel = $WhisperModel"):]
        loop = loop[:loop.index("New-FullReviewRunManifest")]
        self.assertIn("elseif (-not [string]::IsNullOrWhiteSpace([string]$result.TranscriptMissingReason)) {", loop)
        self.assertIn("The transcript could not be made, so no ticket evidence was made from it.", loop)

    def test_the_summary_at_the_end_names_the_missing_transcript(self) -> None:
        self.assertIn('Write-Host ("  No transcript: {0}" -f $item.TranscriptMissingReason) -ForegroundColor Yellow',
                      self.text)


if __name__ == "__main__":
    unittest.main()
