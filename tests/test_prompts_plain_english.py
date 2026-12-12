"""Every prompt for the operator's AI agent opens by asking for a plain-English answer (v0.12.0 usability wave).

An AI agent's answer to the Find my bug reports prompt was right but too technical: timestamps, package paths and
attachment lists first. Each prompt now opens, straight under its title, with one shared section that asks for what
was found and what the operator decides first, in everyday words, and the technical detail after that. The same
section is in the prompts the package itself holds and in the ones the Workbench builds (Find my bug reports' Copy
prompt and the Codex evidence page), and the rest of each prompt is unchanged.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from media_manglers.core.session_review import (  # noqa: E402
    PLAIN_ENGLISH_REPLY,
    build_session_review,
    write_session_review_artifacts,
)
from media_manglers_workbench.evidence import load_evidence_package  # noqa: E402
from media_manglers_workbench.prompts import (  # noqa: E402
    build_claude_prompt,
    build_codex_prompt,
    build_session_prompt,
)
from tests.test_session_review import _candidate  # noqa: E402

FIXTURE_PACKAGE = Path(__file__).resolve().parent / "fixtures" / "workbench" / "evidence_package"


def _sections(prompt: str) -> list[str]:
    return [line for line in prompt.splitlines() if line.startswith("## ")]


class PlainEnglishPromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def assertOpensWithPlainEnglish(self, prompt: str) -> None:  # noqa: N802 - unittest style
        title, blank, *rest = prompt.splitlines()
        self.assertTrue(title.startswith("# "), title)
        self.assertEqual(blank, "")
        self.assertEqual("\n".join(rest).split("\n\n## Your Task")[0], PLAIN_ENGLISH_REPLY,
                         "the plain-English section comes straight after the title, whole")
        sections = _sections(prompt)
        self.assertEqual(sections[:2], ["## Answer In Plain English", "## Your Task"])
        self.assertLess(sections.index("## Answer In Plain English"), sections.index("## What To Produce"))
        # The approval gate and the issue drafts are still asked for, after the summary.
        self.assertIn("Produce **draft GitHub issues**", prompt)
        self.assertIn("until the operator approves the list", prompt)
        self.assertIn('in the order "Answer In Plain English"', prompt)

    def test_the_section_asks_for_what_was_found_and_the_first_decision_before_the_details(self) -> None:
        text = PLAIN_ENGLISH_REPLY
        found = text.index("**What you found**")
        decide = text.index("**What the operator needs to decide first**")
        details = text.index("**The details**")
        self.assertLess(found, decide)
        self.assertLess(decide, details)
        self.assertIn("plain English", text)
        self.assertIn("Keep timestamps, file paths and file lists out of the first two parts", text)

    def test_the_session_prompts_the_package_holds_open_with_it(self) -> None:
        session = build_session_review(
            candidates=[_candidate("ticket-001", 5, "the overlay sector colours reset")],
            review_needed=[], marker_audit={})
        write_session_review_artifacts(self.root, session)
        for name in ("session.codex.md", "session.claude.md"):
            with self.subTest(prompt=name):
                self.assertOpensWithPlainEnglish(
                    (self.root / "operator-drafts" / name).read_text(encoding="utf-8"))

    def test_the_prompts_the_workbench_builds_open_with_it(self) -> None:
        root = self.root / "evidence_package"
        shutil.copytree(FIXTURE_PACKAGE, root)
        package = load_evidence_package(root)
        candidate = package.candidates[0]
        prompts = {
            "session, Claude Code": build_session_prompt(package, "Claude Code"),
            "session, Codex": build_session_prompt(package, "Codex"),
            "one candidate, Codex": build_codex_prompt(package, candidate),
            "one candidate, Claude Code": build_claude_prompt(package, candidate),
        }
        for name, prompt in prompts.items():
            with self.subTest(prompt=name):
                self.assertOpensWithPlainEnglish(prompt)


if __name__ == "__main__":
    unittest.main()
