"""Reviewer details: name, email and phone, set from a menu and confirmed at start-up.

Lab request for 0.1.1-alpha.3: the reviewer setting was buried in Settings and
held only a name. It is now *File > Set Reviewer...*, shown in the status bar,
requires all three details, and is confirmed at every start-up.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from omr_scanner.config import AppConfig, load_app_config, reviewer_problems
from omr_scanner.gui.main_window import MainWindow
from omr_scanner.gui.reviewer_dialog import ReviewerDialog

COMPLETE = ("Dr. A. Rahman", "rahman@example.com", "+880 1712 345678")


class TestValidation:
    def test_complete_details_have_no_problems(self) -> None:
        assert reviewer_problems(*COMPLETE) == []

    @pytest.mark.parametrize(
        ("name", "email", "phone"),
        [
            ("", COMPLETE[1], COMPLETE[2]),
            ("   ", COMPLETE[1], COMPLETE[2]),
            (COMPLETE[0], "", COMPLETE[2]),
            (COMPLETE[0], "rahman.example.com", COMPLETE[2]),
            (COMPLETE[0], "rahman@example", COMPLETE[2]),
            (COMPLETE[0], COMPLETE[1], ""),
            (COMPLETE[0], COMPLETE[1], "12345"),
            (COMPLETE[0], COMPLETE[1], "call me"),
        ],
    )
    def test_each_field_is_mandatory_and_checked(self, name: str, email: str, phone: str):
        assert len(reviewer_problems(name, email, phone)) == 1

    def test_the_config_knows_when_it_is_complete(self) -> None:
        assert not AppConfig().reviewer_complete
        assert not AppConfig(reviewer_name="Someone").reviewer_complete
        assert AppConfig().with_reviewer(*COMPLETE).reviewer_complete

    def test_details_are_trimmed(self) -> None:
        config = AppConfig().with_reviewer(" A ", " a@b.co ", " 0171 234567 ")
        assert (config.reviewer_name, config.reviewer_email, config.reviewer_phone) == (
            "A",
            "a@b.co",
            "0171 234567",
        )

    def test_a_config_written_before_this_loads(self, tmp_path: Path) -> None:
        path = tmp_path / "old.json"
        path.write_text('{"config_version": 1, "reviewer_name": "Old"}', encoding="utf-8")
        config = load_app_config(path, strict=True)
        assert config.reviewer_name == "Old"
        assert config.reviewer_email == ""
        assert not config.reviewer_complete


class TestTheDialog:
    def test_save_is_refused_until_every_detail_is_complete(self, qtbot) -> None:
        dialog = ReviewerDialog()
        qtbot.addWidget(dialog)
        assert not dialog.ok_button.isEnabled()
        dialog.name_edit.setText(COMPLETE[0])
        dialog.email_edit.setText(COMPLETE[1])
        assert not dialog.ok_button.isEnabled()
        assert dialog.problem_label.text()
        dialog.phone_edit.setText(COMPLETE[2])
        assert dialog.ok_button.isEnabled()
        assert dialog.details() == COMPLETE

    def test_accept_does_not_close_an_incomplete_dialog(self, qtbot) -> None:
        dialog = ReviewerDialog("Only a name")
        qtbot.addWidget(dialog)
        dialog.accept()
        assert dialog.result() != QDialog.DialogCode.Accepted

    def test_the_confirmation_says_so(self, qtbot) -> None:
        dialog = ReviewerDialog(*COMPLETE, confirm=True)
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() == "Confirm Reviewer"
        assert dialog.ok_button.text() == "Yes, continue"
        assert dialog.ok_button.isEnabled()


@pytest.fixture
def window(qtbot, tmp_path: Path) -> MainWindow:
    main_window = MainWindow(config=AppConfig(), config_path=tmp_path / "config.json")
    qtbot.addWidget(main_window)
    return main_window


def answer_dialog(monkeypatch: pytest.MonkeyPatch, details: tuple[str, str, str] | None):
    """Make the next ReviewerDialog return ``details`` (``None`` = cancel), and record it."""
    seen: list[ReviewerDialog] = []

    def fake_exec(self: ReviewerDialog) -> int:
        seen.append(self)
        if details is None:
            return QDialog.DialogCode.Rejected
        self.name_edit.setText(details[0])
        self.email_edit.setText(details[1])
        self.phone_edit.setText(details[2])
        return QDialog.DialogCode.Accepted

    def fake_show(self: ReviewerDialog) -> None:
        # The start-up prompt is shown non-modally; answer it the same way.
        if fake_exec(self) == QDialog.DialogCode.Accepted:
            self.accept()
        else:
            self.reject()

    monkeypatch.setattr(ReviewerDialog, "exec", fake_exec)
    monkeypatch.setattr(ReviewerDialog, "show", fake_show)
    return seen


class TestTheMainWindow:
    def test_there_is_a_set_reviewer_menu_item(self, window: MainWindow) -> None:
        assert window.set_reviewer_action.text() == "Set &Reviewer..."
        assert window.set_reviewer_action in window.menuBar().actions()[0].menu().actions()

    def test_the_status_bar_says_who_is_reviewing(self, window: MainWindow) -> None:
        assert "not set" in window.reviewer_status_button.text()
        window.apply_reviewer(*COMPLETE)
        assert window.reviewer_status_button.text() == f"Reviewer: {COMPLETE[0]}"

    def test_set_reviewer_saves_all_three(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        answer_dialog(monkeypatch, COMPLETE)
        assert window.set_reviewer()
        saved = load_app_config(tmp_path / "config.json", strict=True)
        assert (saved.reviewer_name, saved.reviewer_email, saved.reviewer_phone) == COMPLETE

    def test_startup_asks_when_details_are_missing(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = answer_dialog(monkeypatch, COMPLETE)
        window.confirm_reviewer_at_startup()
        assert seen and seen[0].windowTitle() == "Set Reviewer"
        assert window._config.reviewer_complete

    def test_startup_asks_to_confirm_saved_details(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        window.apply_reviewer(*COMPLETE)
        seen = answer_dialog(monkeypatch, COMPLETE)
        window.confirm_reviewer_at_startup()
        assert seen and seen[0].windowTitle() == "Confirm Reviewer"

    def test_a_different_person_can_take_over_at_startup(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        window.apply_reviewer(*COMPLETE)
        other = ("B. Karim", "karim@example.com", "01811 223344")
        answer_dialog(monkeypatch, other)
        window.confirm_reviewer_at_startup()
        assert window._config.reviewer_name == "B. Karim"

    def test_cancelling_at_startup_keeps_the_application_usable(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answer_dialog(monkeypatch, None)
        window.confirm_reviewer_at_startup()
        assert not window._config.reviewer_complete
        assert "Set Reviewer" in window.statusBar().currentMessage()


class TestTheStartupPromptDoesNotBlockClosing:
    def test_it_is_not_modal_and_closes_with_the_window(self, qtbot, window: MainWindow) -> None:
        window.show()
        window.confirm_reviewer_at_startup()
        dialog = window.findChild(ReviewerDialog, "startupReviewerDialog")
        assert dialog is not None and dialog.isVisible()
        assert not dialog.isModal()
        assert window.close()
        assert not dialog.isVisible()
