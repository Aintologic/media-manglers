"""The start-up notice for a missing tool (188; Wave I-C).

A bar across the top of the page area, never a dialog: it names each missing tool in plain words, with a button for
each that does what the tool's row in Settings > Dependencies does first (Download from Media Manglers itself,
Repair, or the official page), and offers Open Settings > Dependencies and Not now. It is decided once per launch,
by the first readiness check that finishes, and never blocks anything; Start stays blocked by the readiness rules as
before.

Two kinds (Wave I-C): a required tool that is missing (reviews cannot start) is said on the strong red of a failure,
white text and white-bordered buttons, impossible to miss in either theme; when only optional tools are missing
(yt-dlp and Deno, for web videos), the bar keeps the amber of "needs a look".
"""

from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from .dependencies import OPEN_PAGE, row_buttons
from .resources import DependencyStatus
from .tool_sources import TOOL_SOURCES

REQUIRED = "required"
OPTIONAL = "optional"


def missing_required_tools(dependencies: Iterable[DependencyStatus]) -> list[DependencyStatus]:
    """Required tools the check could not use, in the order the check lists them."""

    return [
        item
        for item in dependencies
        if item.required and not item.ready and item.key in TOOL_SOURCES
    ]


def optional_tool_gaps(dependencies: Iterable[DependencyStatus]) -> list[DependencyStatus]:
    """Optional tools that are not on this PC and that Media Manglers gets itself (yt-dlp and Deno), in the order
    the check lists them. VLC is not one: it is needed only for one player choice, and its row says so."""

    return [
        item
        for item in dependencies
        if not item.required and item.status == "needs_setup" and item.key in TOOL_SOURCES
        and item.action_kind == "download_tool"
    ]


class MissingToolsNotice(QFrame):
    def __init__(
        self,
        open_page: Callable[[str], None],
        open_settings: Callable[[], None],
        parent: QWidget | None = None,
        *,
        fix: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("missingToolsNotice")
        self.setAccessibleName("Missing tools notice")
        self._open_page = open_page
        self._open_settings = open_settings
        # The row's own fix (Download by Media Manglers, Repair): called with the tool's key and the action's kind.
        self._fix = fix
        self._decided = False
        self.severity = ""
        self.download_buttons: dict[str, QPushButton] = {}
        # One row, floating over the top edge of the page area rather than pushing the pages down:
        # the pages are laid out for the window's height and Home has no room to spare. A message
        # too long for the row is cut, and shown whole on hover.
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 12, 4)
        self.message = QLabel()
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.message, 1)
        self._downloads = QHBoxLayout()
        layout.addLayout(self._downloads)
        self.settings_button = QPushButton("Open Settings > Dependencies")
        self.settings_button.clicked.connect(self._settings_clicked)
        self.not_now_button = QPushButton("Not now")
        self.not_now_button.clicked.connect(self.hide)
        layout.addWidget(self.settings_button)
        layout.addWidget(self.not_now_button)
        self.hide()
        if parent is not None:
            parent.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._place()
        return False

    def _place(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(0, 0, parent.width(), self.sizeHint().height())
            self.raise_()

    def showEvent(self, event) -> None:  # noqa: N802
        self._place()
        super().showEvent(event)

    def show_once(self, dependencies: Iterable[DependencyStatus], *, include_optional: bool = True) -> None:
        """Decide the bar for this launch. ``include_optional`` is False when the operator already said Not now to
        the first-launch question, so optional tools are not brought up again at start-up."""

        dependencies = list(dependencies)
        missing = missing_required_tools(dependencies)
        severity = REQUIRED if missing else ""
        if not missing and include_optional:
            missing = optional_tool_gaps(dependencies)
            severity = OPTIONAL if missing else ""
        if self._decided:
            # Later checks never bring it back. One that finds everything takes it away, and one
            # that finds fewer tools missing updates what it names.
            if not missing:
                self.hide()
            elif not self.isHidden():
                self._fill(missing, severity)
            return
        self._decided = True
        if not missing:
            return
        self._fill(missing, severity)
        self.show()

    def _set_severity(self, severity: str) -> None:
        self.severity = severity
        self.setProperty("severity", severity)
        # The style sheet picks the colours by this property; it is read again only when the style is re-applied.
        for widget in (self, *self.findChildren(QWidget)):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def _fill(self, missing: list[DependencyStatus], severity: str) -> None:
        for button in self.download_buttons.values():
            self._downloads.removeWidget(button)
            button.deleteLater()
        self.download_buttons.clear()
        names = [item.name for item in missing]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        many = len(names) > 1
        if severity == REQUIRED:
            text = (f"Missing: {listed}. Reviews cannot start until {'they are' if many else 'it is'} installed; "
                    "everything else still works.")
        else:
            # Wave I-C: one word for the tools named, both times: "them" for two, "it" for one.
            pronoun = "them" if many else "it"
            text = (f"Not set up yet: {listed}. Web-video reviews need {pronoun}; everything else works without "
                    f"{pronoun}.")
        self.message.setText(text)
        self.message.setToolTip(text)
        for item in missing:
            label, kind = (row_buttons(item) or [("Download", OPEN_PAGE)])[0]
            if kind not in {OPEN_PAGE, "download_tool", "repair_app"} or (kind != OPEN_PAGE and self._fix is None):
                label, kind = "Download", OPEN_PAGE
            button = QPushButton(f"{label} {item.name}")
            button.setAccessibleName(f"{label} {item.name}")
            if kind == OPEN_PAGE:
                button.setToolTip(f"Open the official {item.name} page in your browser")
                button.clicked.connect(lambda checked=False, key=item.key: self._open_page(key))
            else:
                button.setToolTip(
                    f"Download {item.name} from its official release into Media Manglers' own tools folder"
                    if kind == "download_tool" else f"How to put back Media Manglers' own {item.name}")
                button.clicked.connect(lambda checked=False, key=item.key, action=kind: self._fix(key, action))
            self._downloads.addWidget(button)
            self.download_buttons[item.key] = button
        self._set_severity(severity)

    def drop(self, keys: Iterable[str]) -> None:
        """Wave I-C: a download of these tools has started (the first-launch setup, or a row's Download), so the bar
        no longer offers them: its buttons for them go, and with none left the bar goes too. A later readiness check
        says what is still missing."""

        keys = {str(key) for key in keys}
        if self.isHidden() or not keys:
            return
        for key in [key for key in self.download_buttons if key in keys]:
            button = self.download_buttons.pop(key)
            self._downloads.removeWidget(button)
            button.deleteLater()
        if not self.download_buttons:
            self.hide()

    def _settings_clicked(self) -> None:
        self.hide()
        self._open_settings()
