"""Which Whisper model this PC's memory can load (Wave I-C hand-test fixes).

A review with every option left as it is stopped at the transcript in a Windows Sandbox with Windows' default memory:
the default model, medium, did not fit. These tests hold the rules that now pick a model that fits, say so before a
review starts, and explain an out-of-memory stop in plain words.
"""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import whisper_fit  # noqa: E402
from media_manglers_workbench.metadata import SETTING_METADATA  # noqa: E402


class NeedTests(unittest.TestCase):
    def test_each_model_needs_its_measured_peak_with_room_on_top(self) -> None:
        # The peak, plus a fifth, plus half a GB: base.en 1215 -> 1970, small 2267 -> 3233, medium 7014 -> 8929.
        self.assertEqual(whisper_fit.need_mb("base.en"), 1970)
        self.assertEqual(whisper_fit.need_mb("small"), 3233)
        self.assertEqual(whisper_fit.need_mb("medium"), 8929)
        self.assertGreater(whisper_fit.need_mb("large"), whisper_fit.need_mb("medium"))

    def test_a_model_or_memory_that_is_not_known_is_never_refused(self) -> None:
        self.assertIsNone(whisper_fit.need_mb("tiny"))
        self.assertTrue(whisper_fit.fits("tiny", 10))
        self.assertTrue(whisper_fit.fits("medium", None))
        self.assertFalse(whisper_fit.fits("medium", 8000))
        self.assertTrue(whisper_fit.fits("medium", 8929))

    def test_the_largest_model_that_fits_is_offered(self) -> None:
        self.assertEqual(whisper_fit.largest_fitting(4000), "small")
        self.assertEqual(whisper_fit.largest_fitting(2500), "base.en")
        self.assertEqual(whisper_fit.largest_fitting(1500), "")
        self.assertEqual(whisper_fit.largest_fitting(64000, at_most="small"), "small")
        self.assertEqual(whisper_fit.largest_fitting(64000, at_most="base.en"), "base.en")

    def test_the_next_model_down(self) -> None:
        self.assertEqual(whisper_fit.smaller_model("medium"), "small")
        self.assertEqual(whisper_fit.smaller_model("small"), "base.en")
        self.assertEqual(whisper_fit.smaller_model("base.en"), "")
        # A model the list does not have (an older saved name) is treated as larger than every model in it.
        self.assertEqual(whisper_fit.smaller_model("large-v3"), "large")


class FirstLaunchChoiceTests(unittest.TestCase):
    def test_without_a_graphics_card_the_choice_stops_at_small(self) -> None:
        self.assertEqual(whisper_fit.default_review_model(8192), "small")
        self.assertEqual(whisper_fit.default_review_model(65536), "small")

    def test_with_a_graphics_card_medium_is_chosen_when_it_fits(self) -> None:
        self.assertEqual(whisper_fit.default_review_model(16384, gpu=True), "medium")
        self.assertEqual(whisper_fit.default_review_model(8192, gpu=True), "small")

    def test_a_small_pc_gets_base_en_and_an_unknown_pc_gets_small(self) -> None:
        self.assertEqual(whisper_fit.default_review_model(4096), "base.en")
        self.assertEqual(whisper_fit.default_review_model(2048), "base.en")
        self.assertEqual(whisper_fit.default_review_model(None), "small")

    def test_the_models_offered_are_the_review_setting_s_choices(self) -> None:
        setting = next(item for item in SETTING_METADATA if item.key == "whisper_model")
        self.assertEqual(tuple(setting.allowed_values), whisper_fit.REVIEW_MODELS)
        self.assertEqual(setting.default, "small")
        self.assertEqual(set(whisper_fit.MODEL_BYTES), set(whisper_fit.REVIEW_MODELS))


class WordingTests(unittest.TestCase):
    def test_an_out_of_memory_error_is_recognised_in_its_usual_forms(self) -> None:
        torch_error = RuntimeError("[enforce fail at alloc_cpu.cpp:117] data. DefaultCPUAllocator: not enough memory: "
                                   "you tried to allocate 1048576 bytes.")
        self.assertTrue(whisper_fit.is_out_of_memory(torch_error))
        self.assertTrue(whisper_fit.is_out_of_memory(MemoryError()))
        self.assertTrue(whisper_fit.is_out_of_memory("OSError: The paging file is too small for this operation"))
        self.assertFalse(whisper_fit.is_out_of_memory(ValueError("The audio file has no sound.")))

    def test_the_out_of_memory_text_names_the_model_both_amounts_and_a_model_that_fits(self) -> None:
        text = whisper_fit.out_of_memory_text("medium", 4000)
        self.assertIn("Whisper model medium needs about 8.7 GB of free memory", text)
        self.assertIn("this PC had about 3.9 GB free", text)
        self.assertIn("Choose the model small in New Review (it needs about 3.2 GB)", text)
        self.assertNotIn("DefaultCPUAllocator", text)

    def test_with_nothing_smaller_the_text_says_what_else_to_do(self) -> None:
        text = whisper_fit.out_of_memory_text("base.en", 1000)
        self.assertNotIn("Choose the model", text)
        self.assertIn("Close other programs", text)
        unknown = whisper_fit.out_of_memory_text("medium", None)
        self.assertNotIn("had about", unknown)
        self.assertNotIn("Choose the model", unknown)

    def test_the_start_question_offers_the_model_that_fits(self) -> None:
        question = whisper_fit.memory_short_text("medium", 4000, "small")
        self.assertIn("about 3.9 GB of memory free", question)
        self.assertIn("medium needs about 8.7 GB", question)
        self.assertTrue(question.endswith("Use small for this review?"))
        none_fit = whisper_fit.memory_short_text("base.en", 1000, "")
        self.assertIn("No Whisper model fits", none_fit)
        self.assertIn("start anyway", none_fit)

    def test_the_setting_help_and_starts_question_give_medium_the_same_size(self) -> None:
        # They said 8.9 GB and 8.7 GB for the same measured figure (divided by 1,000 in one place, 1,024 in the
        # other); the help text now reads it from here, as Start's question does.
        help_text = next(item.tooltip for item in SETTING_METADATA if item.key == "whisper_model")
        size = whisper_fit.gb_text(whisper_fit.need_mb("medium"))
        self.assertEqual(size, "8.7 GB")
        self.assertIn(f"Medium needs about {size} of free memory", help_text)
        self.assertIn(f"medium needs about {size}", whisper_fit.memory_short_text("medium", 4000, "small"))
        self.assertNotIn("8.9 GB", help_text)

    def test_download_sizes_read_as_people_say_them(self) -> None:
        self.assertEqual(whisper_fit.download_text("base.en"), "145 MB")
        self.assertEqual(whisper_fit.download_text("small"), "484 MB")
        self.assertEqual(whisper_fit.download_text("medium"), "1.5 GB")
        self.assertEqual(whisper_fit.download_text("tiny"), "")
        self.assertEqual(whisper_fit.gb_text(8192), "8.0 GB")


class MeasuredSandboxTests(unittest.TestCase):
    """The rule against what the Wave I-C measurements found in clean Windows Sandboxes (no graphics card)."""

    # Windows' default memory: 4 GB of memory, about 2.1 GB free, 5.7 GB Windows could promise and 3.9 GB of it left.
    DEFAULT = whisper_fit.MemoryStatus(4095, 2147, 5823, 3965)
    # MemoryInMB 8192: about 5.9 GB free, 9.7 GB Windows could promise and 7.7 GB of it left.
    EIGHT_GB = whisper_fit.MemoryStatus(8191, 6032, 9919, 7907)

    def test_a_model_fits_in_what_windows_can_still_promise_not_the_free_chips_alone(self) -> None:
        self.assertEqual(self.DEFAULT.free_mb, 3965)
        self.assertEqual(whisper_fit.MemoryStatus(4095, 2147).free_mb, 2147, "the chips when nothing else is known")

    def test_at_default_memory_base_en_and_small_fit_and_medium_does_not(self) -> None:
        # Measured there: base.en and small made their transcripts at full speed; medium ran out of memory.
        self.assertTrue(whisper_fit.fits("base.en", self.DEFAULT.free_mb))
        self.assertTrue(whisper_fit.fits("small", self.DEFAULT.free_mb))
        self.assertFalse(whisper_fit.fits("medium", self.DEFAULT.free_mb))
        self.assertEqual(whisper_fit.largest_fitting(self.DEFAULT.free_mb, at_most="small"), "small")

    def test_at_8_gb_medium_is_not_offered_because_it_came_within_a_gb_of_running_out(self) -> None:
        # Measured there: medium finished, with only 757 MB left that Windows could promise.
        self.assertFalse(whisper_fit.fits("medium", self.EIGHT_GB.free_mb))
        self.assertTrue(whisper_fit.fits("small", self.EIGHT_GB.free_mb))

    def test_the_first_launch_choice_for_each_sandbox(self) -> None:
        self.assertEqual(whisper_fit.default_review_model(self.DEFAULT.total_mb), "base.en")
        self.assertEqual(whisper_fit.default_review_model(self.EIGHT_GB.total_mb), "small")


class MemoryStatusTests(unittest.TestCase):
    def test_in_the_suite_start_sees_room_for_every_model(self) -> None:
        # The suite gives every test a PC where each model fits (conftest), so no test's review depends on the memory
        # free on the PC running the suite. Wave I-C: a review test failed while a Windows Sandbox was open beside it.
        status = whisper_fit.memory_status()
        assert status is not None
        for model in whisper_fit.REVIEW_MODELS:
            self.assertTrue(whisper_fit.fits(model, status.free_mb), model)

    @pytest.mark.real_memory
    def test_this_pc_reports_its_memory(self) -> None:
        status = whisper_fit.memory_status()
        self.assertIsNotNone(status)
        assert status is not None
        self.assertGreater(status.total_mb, 0)
        self.assertGreater(status.available_mb, 0)
        self.assertLessEqual(status.available_mb, status.total_mb)
        self.assertGreaterEqual(status.free_mb, 0)
        self.assertGreaterEqual(status.commit_limit_mb, status.commit_available_mb)


if __name__ == "__main__":
    unittest.main()
