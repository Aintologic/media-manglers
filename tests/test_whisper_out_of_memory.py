"""A transcript that runs out of memory says so in plain words (Wave I-C hand-test fixes).

In the hand test the Whisper model medium did not fit in a Windows Sandbox's memory, and the review showed PyTorch's
own allocator error. The Whisper helper now turns that error into one or two sentences that name the model, the memory
it needs, the memory that was free, and a model that fits. The helper's command line passes ``str(error)`` on to the
backend unchanged, so these sentences are what the operator reads.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import whisper_fit  # noqa: E402
from media_manglers.providers import whisper_local  # noqa: E402

_PROBE = {
    "python_path": "python.exe", "python_version": "3.12", "torch_version": "2.0", "cuda_version": "",
    "cuda_available": False, "cuda_device_count": 0, "cuda_device_names": [], "selected_device": "cpu",
    "classification_label": "ready", "classification_summary": "ready", "error": "",
}

_TORCH_OUT_OF_MEMORY = ("[enforce fail at alloc_cpu.cpp:117] data. DefaultCPUAllocator: not enough memory: you tried "
                        "to allocate 26214400 bytes.")


class OutOfMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.audio = self.root / "audio.wav"
        self.audio.write_bytes(b"RIFF")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _transcribe(self, error: BaseException, free_mb: int | None = 4000) -> BaseException:
        memory = whisper_fit.MemoryStatus(8192, free_mb) if free_mb is not None else None
        request = {"audio_path": str(self.audio), "output_dir": str(self.root / "out"), "model_name": "medium",
                   "heartbeat_interval_seconds": 60}
        with mock.patch.object(whisper_local, "probe_environment", return_value=dict(_PROBE)), \
                mock.patch.object(whisper_local, "_run_transcription", side_effect=error), \
                mock.patch.object(whisper_fit, "memory_status", return_value=memory), \
                mock.patch.object(whisper_local, "_log"):
            with self.assertRaises(BaseException) as caught:
                whisper_local.transcribe_from_request(request)
        return caught.exception

    def test_pytorch_s_allocator_error_becomes_a_plain_sentence(self) -> None:
        error = self._transcribe(RuntimeError(_TORCH_OUT_OF_MEMORY))
        self.assertIsInstance(error, whisper_fit.WhisperOutOfMemory)
        text = str(error)
        self.assertTrue(text.startswith("The transcript could not be made: the Whisper model medium needs about "
                                        "8.7 GB of free memory; this PC had about 3.9 GB free"), text)
        self.assertIn("Choose the model small in New Review", text)
        self.assertNotIn("DefaultCPUAllocator", text)
        # The library's own error stays attached for the log.
        self.assertIn("DefaultCPUAllocator", str(error.__cause__))

    def test_python_s_memory_error_is_explained_too(self) -> None:
        error = self._transcribe(MemoryError())
        self.assertIsInstance(error, whisper_fit.WhisperOutOfMemory)
        self.assertIn("ran out of memory while loading", str(error))

    def test_without_a_memory_figure_the_sentence_leaves_the_amount_out(self) -> None:
        error = self._transcribe(RuntimeError(_TORCH_OUT_OF_MEMORY), free_mb=None)
        self.assertIsInstance(error, whisper_fit.WhisperOutOfMemory)
        self.assertNotIn("had about", str(error))

    def test_any_other_error_is_passed_on_as_it_was(self) -> None:
        original = ValueError("The audio file has no sound.")
        error = self._transcribe(original)
        self.assertIs(error, original)


if __name__ == "__main__":
    unittest.main()
