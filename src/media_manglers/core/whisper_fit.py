"""Which Whisper model this PC's memory can load (Wave I-C hand-test fixes).

Whisper builds a model in the computer's memory before it uses it, also when a graphics card then runs it: the file
is read, and the model is made from it at full size. A model that does not fit stops the transcript with an
out-of-memory error, as a review with the model medium did in a Windows Sandbox with Windows' default memory.

The peaks below were measured with the app's own backend making a transcript on the CPU in a clean Windows Sandbox
with 8 GB of memory and no graphics card: the Windows "peak private bytes" of the Whisper helper process, which is
everything it held at once (the speech libraries, the model, the sound). The numbers are in the Wave I-C report.

What decides whether a model loads is not the memory chips alone: Windows lets a program spill into its page file on
disk, and a load fails only when Windows cannot promise the program any more memory (its "commit limit"). In a Sandbox
with Windows' default memory (4 GB, about 2 GB of it free, about 3.9 GB that Windows could still promise) base.en and
small made their transcripts at full speed, and medium ran out of memory while loading. So a model fits when what
Windows can still promise programs (``MemoryStatus.free_mb``) covers its peak with room to spare.

Three uses, all in plain words for the operator:

* At first launch, the review model is chosen from the PC's total memory (``default_review_model``).
* At Start, a model that does not fit in the memory free now is said before anything starts, with the largest model
  that fits offered instead (``largest_fitting``, ``memory_short_text``).
* When a transcript still runs out of memory, the helper says which model, how much it needs and how much was free
  (``WhisperOutOfMemory``, ``out_of_memory_text``) instead of the library's own error.
"""

from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass

from . import process_tree

# The review models the Workbench offers, smallest first. base.en understands English only; the others understand
# every language Whisper knows.
REVIEW_MODELS = ("base.en", "small", "medium", "large")

# The size of each model's download, in bytes (the file Whisper publishes).
MODEL_BYTES = {
    "base.en": 145_261_783,
    "small": 483_617_219,
    "medium": 1_528_008_539,
    "large": 3_087_371_615,
}

# Peak memory of the Whisper helper process while it made a transcript on the CPU, in MB (measured, see above).
MEASURED_PEAK_MB = {
    "base.en": 1215,
    "small": 2267,
    "medium": 7014,
}
# Not measured: large is about twice medium (1,550 million parameters against 769 million), so its peak is medium's
# scaled by that.
ESTIMATED_PEAK_MB = {"large": round(MEASURED_PEAK_MB["medium"] * 1550 / 769)}

# Room on top of a model's peak: other programs come and go while a review runs, and a long recording holds more sound
# in memory than the short clip the peaks were measured with.
SAFETY_FACTOR = 1.2
SAFETY_EXTRA_MB = 512

# At first launch the memory free later is not known, so the choice is made from the PC's total memory less what
# Windows and the Workbench itself keep using (about 2.5 GB in a clean Windows Sandbox).
RESERVED_MB = 2560

# On the CPU, medium took about twice as long as small for the same recording, and large longer again, so without a
# graphics card the first-launch choice stops at small; medium stays one choice away in New Review.
CPU_DEFAULT_LIMIT = "small"


class WhisperOutOfMemory(MemoryError):
    """The transcript stopped because the model did not fit in the memory free; the message says it plainly."""


@dataclass(frozen=True, slots=True)
class MemoryStatus:
    # The memory chips: all of them, and the part free now.
    total_mb: int
    available_mb: int
    # What Windows can promise programs, the memory chips and the page file together (its commit limit), and the part
    # it can still promise now; 0 where not known.
    commit_limit_mb: int = 0
    commit_available_mb: int = 0

    @property
    def free_mb(self) -> int:
        """The memory a model can be loaded into now: what Windows can still promise programs, where known."""

        return self.commit_available_mb or self.available_mb


def peak_mb(model: str) -> int | None:
    """The model's peak while it makes a transcript, measured or estimated; None for a model not in the tables."""

    name = str(model or "").strip()
    return MEASURED_PEAK_MB.get(name) or ESTIMATED_PEAK_MB.get(name)


def need_mb(model: str) -> int | None:
    """The free memory the model needs to make a transcript safely, in MB; None when not known."""

    peak = peak_mb(model)
    if peak is None:
        return None
    return int(math.ceil(peak * SAFETY_FACTOR + SAFETY_EXTRA_MB))


def fits(model: str, available_mb: int | None) -> bool:
    """True when the model fits in ``available_mb``; a model or a memory figure that is not known is never refused."""

    need = need_mb(model)
    return need is None or available_mb is None or int(available_mb) >= need


def largest_fitting(available_mb: int | None, *, models: tuple[str, ...] = REVIEW_MODELS,
                    at_most: str = "") -> str:
    """The largest of ``models`` that fits in ``available_mb`` (no larger than ``at_most`` when given); "" when none
    does."""

    order = [name for name in REVIEW_MODELS if name in models]
    if at_most in order:
        order = order[: order.index(at_most) + 1]
    for name in reversed(order):
        if fits(name, available_mb):
            return name
    return ""


def default_review_model(total_mb: int | None, *, gpu: bool = False) -> str:
    """The review model chosen at first launch: the largest that fits in the PC's total memory with room for Windows,
    no larger than small without a graphics card (speed) and no larger than medium with one. base.en when nothing
    fits, and small when the memory is not known."""

    if total_mb is None:
        return CPU_DEFAULT_LIMIT
    budget = int(total_mb) - RESERVED_MB
    return largest_fitting(budget, at_most="medium" if gpu else CPU_DEFAULT_LIMIT) or "base.en"


def memory_status() -> MemoryStatus | None:
    """The PC's memory, what is free now and what Windows can still promise programs, in MB, as Windows reports them;
    None where not known."""

    if sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415 - Windows only

            class _Status(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None
            return MemoryStatus(int(status.ullTotalPhys // 1048576), int(status.ullAvailPhys // 1048576),
                                int(status.ullTotalPageFile // 1048576), int(status.ullAvailPageFile // 1048576))
        except (OSError, AttributeError, ValueError):
            return None
    try:
        values: dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                values[key] = int(rest.split()[0])
        return MemoryStatus(values["MemTotal"] // 1024, values.get("MemAvailable", values["MemFree"]) // 1024)
    except (OSError, KeyError, ValueError, IndexError):
        pass
    # Cross-platform plan, B7: macOS has no /proc/meminfo; the helper asks the system the way Activity Monitor does.
    measured = process_tree.memory_mb()
    return MemoryStatus(*measured) if measured is not None else None


def gb_text(mb: int | float) -> str:
    """'6.5 GB' style wording for a number of MB."""

    return f"{float(mb) / 1024:.1f} GB"


def download_text(model: str) -> str:
    """'466 MB' or '1.5 GB' for the model's download; '' when not known."""

    size = MODEL_BYTES.get(str(model or "").strip())
    if not size:
        return ""
    return f"{size / 1_000_000_000:.1f} GB" if size >= 1_000_000_000 else f"{size / 1_000_000:,.0f} MB"


_OUT_OF_MEMORY = re.compile(
    r"not enough memory|out of memory|DefaultCPUAllocator|MemoryError|cannot allocate memory|bad_alloc"
    r"|paging file is too small",
    re.IGNORECASE,
)


def is_out_of_memory(error: BaseException | str) -> bool:
    """True when an error says the memory ran out (PyTorch's allocator, Python's MemoryError, Windows' paging file)."""

    if isinstance(error, MemoryError):
        return True
    text = f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error or "")
    return bool(_OUT_OF_MEMORY.search(text))


def out_of_memory_text(model: str, available_mb: int | None) -> str:
    """What happened when a transcript ran out of memory, and what to choose instead, in one or two sentences."""

    need = need_mb(model)
    free = f"; this PC had about {gb_text(available_mb)} free" if available_mb is not None else ""
    needs = f" needs about {gb_text(need)} of free memory" if need else " needs more memory than this PC had free"
    limit = smaller_model(model)
    smaller = largest_fitting(available_mb, at_most=limit) if available_mb is not None and limit else ""
    instead = (f" Choose the model {smaller} in New Review (it needs about {gb_text(need_mb(smaller) or 0)}), or close "
               "other programs and start again." if smaller else
               " Close other programs and start again, or make the transcript on a PC with more memory.")
    return (f"The transcript could not be made: the Whisper model {model}{needs}{free}, and it ran out of memory "
            f"while loading.{instead}")


def memory_short_text(model: str, available_mb: int, suggestion: str) -> str:
    """The question at Start when the chosen model does not fit in the memory free now."""

    need = need_mb(model) or 0
    first = (f"This PC has about {gb_text(available_mb)} of memory free, and the Whisper model {model} needs about "
             f"{gb_text(need)} to make the transcript, so the review would stop at the transcript.")
    if suggestion:
        return (f"{first} The model {suggestion} fits (it needs about {gb_text(need_mb(suggestion) or 0)}). Use "
                f"{suggestion} for this review?")
    return (f"{first} No Whisper model fits in the memory free now. Close other programs and try again, or start "
            "anyway: the review then makes everything except the transcript.")


def smaller_model(model: str) -> str:
    """The next review model down from ``model`` ("" below base.en); the largest for a model not in the list."""

    name = str(model or "").strip()
    if name not in REVIEW_MODELS:
        return REVIEW_MODELS[-1]
    index = REVIEW_MODELS.index(name)
    return REVIEW_MODELS[index - 1] if index > 0 else ""
