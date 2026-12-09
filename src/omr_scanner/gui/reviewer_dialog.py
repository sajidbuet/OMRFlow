"""Who is sitting at this machine: name, email and phone.

Opened three ways:

* **File > Set Reviewer...** - change the details at any time;
* at start-up when any detail is missing - the application is not used
  anonymously;
* at every other start-up, to *confirm* the details already saved - the
  computer in an examination room is shared, and the person who saved them
  yesterday may not be the person sitting at it today.

All three fields are mandatory: the name is recorded against every decision in
the audit ledger, and the email and phone let the development team reach that
person about a sheet afterwards (operator report, evidence package). The
details are kept per Windows user in the application configuration, never in a
project.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.config import reviewer_problems
from omr_scanner.gui.ui_scale import scale_layout


class ReviewerDialog(QDialog):
    """Collect, or confirm, the reviewer's name, email and phone."""

    def __init__(
        self,
        name: str = "",
        email: str = "",
        phone: str = "",
        *,
        confirm: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        """Build the dialog.

        Args:
            name: The saved name, pre-filled.
            email: The saved email, pre-filled.
            phone: The saved phone number, pre-filled.
            confirm: Start-up confirmation of details already saved: the text
                asks whether this is still the person at the machine, and the
                accept button says so.
            parent: Owning widget.
        """
        super().__init__(parent)
        self.setObjectName("reviewerDialog")
        self.setWindowTitle("Confirm Reviewer" if confirm else "Set Reviewer")
        self.setModal(True)

        layout = QVBoxLayout(self)
        scale_layout(layout, spacing=8)

        intro = QLabel(
            "Is this you? Check your details before you start - every correction "
            "and approval you make is recorded against your name."
            if confirm
            else "Who is reviewing on this computer? Every correction and approval "
            "is recorded against your name; your email and phone let the "
            "development team reach you about a sheet. All three are required."
        )
        intro.setObjectName("reviewerIntroLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.name_edit = QLineEdit(name)
        self.name_edit.setObjectName("reviewerNameEdit")
        self.name_edit.setPlaceholderText("e.g. Dr. A. Rahman")
        form.addRow("&Name:", self.name_edit)
        self.email_edit = QLineEdit(email)
        self.email_edit.setObjectName("reviewerEmailEdit")
        self.email_edit.setPlaceholderText("e.g. name@example.com")
        form.addRow("&Email:", self.email_edit)
        self.phone_edit = QLineEdit(phone)
        self.phone_edit.setObjectName("reviewerPhoneEdit")
        self.phone_edit.setPlaceholderText("e.g. +880 1712 345678")
        form.addRow("&Phone:", self.phone_edit)
        layout.addLayout(form)

        self.problem_label = QLabel()
        self.problem_label.setObjectName("reviewerProblemLabel")
        self.problem_label.setWordWrap(True)
        self.problem_label.setStyleSheet("color: #b3261e;")
        layout.addWidget(self.problem_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setObjectName("reviewerOkButton")
        self.ok_button.setText("Yes, continue" if confirm else "Save")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        for edit in (self.name_edit, self.email_edit, self.phone_edit):
            edit.textChanged.connect(self._refresh)
        self._refresh()
        self.setMinimumWidth(420)

    def problems(self) -> list[str]:
        """What is still missing or malformed, empty when the details are complete."""
        return reviewer_problems(
            self.name_edit.text(), self.email_edit.text(), self.phone_edit.text()
        )

    def details(self) -> tuple[str, str, str]:
        """The entered ``(name, email, phone)``, trimmed."""
        return (
            self.name_edit.text().strip(),
            self.email_edit.text().strip(),
            self.phone_edit.text().strip(),
        )

    def accept(self) -> None:
        """Close only when every detail is complete."""
        if self.problems():
            self._refresh()
            return
        super().accept()

    def _refresh(self) -> None:
        problems = self.problems()
        self.problem_label.setText(" ".join(problems))
        self.problem_label.setVisible(bool(problems))
        self.ok_button.setEnabled(not problems)


__all__ = ["ReviewerDialog"]
