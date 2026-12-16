"""When YouTube refuses a download from this network, the app says so in plain English (v0.12.0 usability wave).

In a hand test a Full Review of a public YouTube video failed at the download: YouTube answered "Sign in to confirm
you're not a bot", and the Progress page showed yt-dlp's raw message, which points to command-line options for
signing in that the app does not offer. Now the app says YouTube blocked the download from this network and
suggests downloading the video and using the downloaded file. Signing in to YouTube stays out of scope.

The words exist once in Python (``web_tools.download_blocked_text``, used by the Workbench) and are kept word for
word in each script's ``Get-WebDownloadBlockedText``, as ``Get-ToolSource`` is kept equal to ``tool_sources.py``:
the failure has to be explained even where the scripts' Python helper cannot answer.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import web_tools  # noqa: E402
from media_manglers_workbench.runner import FakeRunner, RunnerResult, _failure_summary  # noqa: E402
import tests.test_hand_test_fixes as hand_test  # noqa: E402
import tests.test_run_control as run_control  # noqa: E402

PLAIN = web_tools.DOWNLOAD_BLOCKED_TEXT
# yt-dlp's words as the hand test showed them (the video id is made up).
RAW = ("ERROR: [youtube] abcdefghijk: Sign in to confirm you're not a bot. This helps protect our community. "
       "Use --cookies-from-browser or --cookies for the authentication. See "
       "https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp for how to manually pass cookies.")
SCRIPTS = (REPO_ROOT / "Video Mangler.ps1", REPO_ROOT / "Audio Mangler.ps1")


class WordingTests(unittest.TestCase):
    def test_the_bot_check_is_recognised_however_the_apostrophe_arrives(self) -> None:
        for text in (RAW, RAW.replace("'", "’"), RAW.replace("'", "â€™"), RAW.replace("'", "?"),
                     "sign in to CONFIRM YOU RE NOT A BOT"):
            with self.subTest(text=text[:60]):
                self.assertEqual(web_tools.download_blocked_text(text), PLAIN)

    def test_other_failures_keep_their_own_words(self) -> None:
        for text in ("ERROR: [youtube] abc: Video unavailable", "HTTP Error 403: Forbidden", "", None,
                     "ERROR: Sign in to confirm your age. This video may be inappropriate for some users."):
            with self.subTest(text=text):
                self.assertEqual(web_tools.download_blocked_text(text), "")

    def test_a_scripts_own_failure_line_with_the_plain_words_is_recognised(self) -> None:
        # With Debug details off, yt-dlp's words never reach the Workbench: only the script's failure line does.
        self.assertEqual(web_tools.download_blocked_text(f"download https://example.invalid/v: {PLAIN}"), PLAIN)

    def test_the_words_say_what_happened_and_what_to_do(self) -> None:
        self.assertIn("YouTube blocked the download from this network", PLAIN)
        self.assertIn("Download the video yourself, then choose the downloaded file as the source", PLAIN)
        for internal in ("--cookies", "yt-dlp", "http"):
            self.assertNotIn(internal, PLAIN)
        self.assertTrue(PLAIN.isascii(), "the scripts are plain ASCII and carry the same words")


class WorkbenchTests(unittest.TestCase):
    def test_the_run_reason_is_the_plain_words_whichever_line_carries_yt_dlps(self) -> None:
        # What the script prints in debug mode: yt-dlp's own line on each try, then its failure.
        stdout = [RAW, "[FAIL] Download complete - something else", "FAIL download https://example.invalid/v: x"]
        self.assertEqual(_failure_summary(stdout, []), PLAIN)
        self.assertEqual(_failure_summary([], [RAW]), PLAIN)
        result = FakeRunner(exit_code=1, stdout=[RAW]).run(["fake"])
        self.assertEqual(result.error, PLAIN)

    def test_with_debug_details_off_the_scripts_failure_line_gives_the_plain_words(self) -> None:
        stdout = ["Downloading web video 1 of 1", f"FAIL download https://example.invalid/v: {PLAIN}"]
        self.assertEqual(_failure_summary(stdout, []), PLAIN)

    def test_a_later_failure_of_another_kind_keeps_its_own_words(self) -> None:
        # Several web addresses: the first was refused, the others carried on, and the run failed later for
        # another reason. That reason is the run's, not YouTube's refusal.
        later = "ERROR: The transcript could not be made: the Whisper model ran out of memory."
        stdout = [RAW, f"FAIL download https://example.invalid/one: {PLAIN}", "Downloading web video 2 of 2", later]
        self.assertEqual(_failure_summary(stdout, []), later.removeprefix("ERROR: "))
        stdout = [f"FAIL download https://example.invalid/one: {PLAIN}",
                  "FAIL download https://example.invalid/two: HTTP Error 403: Forbidden"]
        self.assertEqual(_failure_summary(stdout, []), "download https://example.invalid/two: HTTP Error 403: Forbidden")

    def test_other_failures_are_summarised_as_before(self) -> None:
        stdout = ["FAIL download https://example.invalid/video: HTTP Error 403: Forbidden"]
        self.assertEqual(_failure_summary(stdout, []), "download https://example.invalid/video: HTTP Error 403: Forbidden")


class ProgressPageTests(unittest.TestCase):
    setUpClass = classmethod(hand_test.WindowTests.setUpClass.__func__)
    setUp = hand_test.WindowTests.setUp
    tearDown = hand_test.WindowTests.tearDown
    _window = hand_test.WindowTests._window
    _finish = hand_test.WindowTests._finish

    def test_the_progress_page_says_youtube_blocked_it_and_not_the_raw_message(self) -> None:
        window = self._window()
        result = FakeRunner(exit_code=1, stdout=[RAW]).run(["fake"])
        self._finish(window, [], RunnerResult(status="failed", exit_code=1, error=result.error))
        banner = window.progress_state_banner.text()
        self.assertTrue(banner.startswith(f"Failed — {PLAIN}"), banner)
        self.assertNotIn("--cookies", banner)
        self.assertNotIn("Sign in to confirm", banner)


@unittest.skipUnless(os.name == "nt", "PowerShell behaviour is checked on Windows")
class ScriptTests(unittest.TestCase):
    """Both scripts carry the same words; Video Mangler's download stops at the first refusal and says them."""

    def _powershell(self, script: Path, names: tuple[str, ...], body: str, *, timeout: int = 120) -> dict:
        with tempfile.TemporaryDirectory() as temp:
            wanted = ",".join(f"'{name}'" for name in names)
            source = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                $tokens = $null; $parseErrors = $null
                $ast = [System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$tokens, [ref]$parseErrors)
                $wanted = @({wanted})
                foreach ($node in $ast.FindAll({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $wanted -contains $n.Name }}, $true)) {{
                    Invoke-Expression $node.Extent.Text
                }}
                {body}
                """
            ).strip()
            harness = Path(temp) / "harness.ps1"
            harness.write_text(source, encoding="utf-8")
            run = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                                 capture_output=True, text=True, timeout=timeout)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout.strip().splitlines()[-1])

    def test_each_script_says_the_same_words_as_the_workbench(self) -> None:
        raw = RAW.replace("'", "''")
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                result = self._powershell(script, ("Get-WebDownloadBlockedText",), f"""
                    @{{ blocked = [string](Get-WebDownloadBlockedText -Text '{raw}');
                        curly = [string](Get-WebDownloadBlockedText -Text ('Sign in to confirm you' + [char]0x2019 + 're not a bot'));
                        other = [string](Get-WebDownloadBlockedText -Text 'ERROR: HTTP Error 403: Forbidden');
                        empty = [string](Get-WebDownloadBlockedText -Text '') }} | ConvertTo-Json -Compress
                    """)
                self.assertEqual(result, {"blocked": PLAIN, "curly": PLAIN, "other": "", "empty": ""})

    # The real download function, with the real child-process runner and a stand-in yt-dlp.
    FUNCTIONS = run_control.BackendProgressLimitTests.FUNCTIONS + (
        "Invoke-RemoteVideoDownload",
        "Get-WebDownloadBlockedText",
        "Get-RemoteSourceKind",
        "Test-IsYouTubeUrl",
    )
    PRELUDE = """
        $script:Logs = New-Object System.Collections.Generic.List[string]
        $script:Waits = New-Object System.Collections.Generic.List[int]
        function Write-Log { param([string]$Message, [string]$Level = 'INFO') $script:Logs.Add(('{0} {1}' -f $Level, $Message)) }
        function Write-MMProgressV1 { }
        function Add-LogContentWithRetry { }
        function Get-YouTubeAudioTrackProbe { return $null }
        function Select-YouTubeAudioTrackRequest { return $null }
        # The waits between tries are counted, not slept; the runner's own short polls still sleep.
        function Start-Sleep { param([int]$Seconds, [int]$Milliseconds) if ($Seconds) { $script:Waits.Add($Seconds) } elseif ($Milliseconds) { [Threading.Thread]::Sleep($Milliseconds) } }
        $script:CurrentLogFile = $null
        $script:MMProgressPhase = 'Test'
        $script:MMRunControlPath = ''
        $script:MMRunControlCache = $null
        $script:MMRunControlReadAt = [datetime]::MinValue
        $script:MMCurrentSourcePath = ''
        $script:MMSkipRequested = $false
        $script:MMLastResumeAt = $null
        $script:MMSkipMessagePrefix = 'MM_SKIP_REQUESTED'
        """

    YT_DLP = textwrap.dedent(
        """
        import sys
        with open(CALLS, 'a', encoding='utf-8') as handle:
            handle.write('call\\n')
        sys.stderr.write(MESSAGE + '\\n')
        sys.exit(1)
        """
    )

    def _download(self, message: str) -> tuple[dict, int]:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calls = root / "calls.txt"
            fake = run_control.BackendProgressLimitTests._fake(self, root, "yt-dlp", self.YT_DLP, CALLS=str(calls),
                                                    MESSAGE=message)
            result = self._powershell(REPO_ROOT / "Video Mangler.ps1", self.FUNCTIONS, self.PRELUDE + f"""
                $invoker = [pscustomobject]@{{ FilePath = '{fake}'; Arguments = @(); DisplayName = 'stand-in yt-dlp' }}
                $thrown = ''
                try {{
                    Invoke-RemoteVideoDownload -SourceUrl 'https://www.youtube.com/watch?v=abcdefghijk' -DownloadFolder '{root / "downloads"}' -YtDlpInvoker $invoker -FFmpegExe '' -InteractiveMode $false -HeartbeatSeconds 30 | Out-Null
                }}
                catch {{ $thrown = $_.Exception.Message }}
                @{{ thrown = $thrown; waits = @($script:Waits); logs = @($script:Logs) }} | ConvertTo-Json -Compress
                """)
            tries = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
        return result, tries

    def test_a_refused_youtube_download_stops_at_once_and_says_so_plainly(self) -> None:
        # The apostrophe arrives curly, as YouTube may send it.
        result, tries = self._download(RAW.replace("'", "’"))
        self.assertEqual(result["thrown"], PLAIN)
        self.assertEqual(tries, 1, "the bot check answers every try the same way")
        self.assertEqual(result["waits"], [])
        self.assertTrue(any("YouTube refused the download from this network" in line for line in result["logs"]),
                        result["logs"])

    def test_any_other_download_failure_is_tried_three_times_and_reported_as_before(self) -> None:
        result, tries = self._download("ERROR: [youtube] abcdefghijk: HTTP Error 403: Forbidden")
        self.assertEqual(tries, 3)
        self.assertEqual(result["waits"], [5, 10])
        self.assertNotEqual(result["thrown"], PLAIN)
        self.assertIn("HTTP Error 403", " ".join(result["logs"]))


if __name__ == "__main__":
    unittest.main()
