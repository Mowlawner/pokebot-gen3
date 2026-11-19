"""A desktop notification must never hold the frame loop (supervised run 12: 3.6 s inside set_manual_mode)."""

from pathlib import Path
from types import SimpleNamespace

from modules.gui import desktop_notification as dn


class FakeNotify:
    sent = []

    def __init__(self, **kwargs):
        pass

    def send(self, block=True):
        FakeNotify.sent.append(block)


def _context(enabled=True):
    return SimpleNamespace(
        config=SimpleNamespace(logging=SimpleNamespace(desktop_notifications=enabled)),
        profile=SimpleNamespace(path=Path("/tmp/profile")),
    )


def test_the_notification_is_sent_without_blocking(monkeypatch):
    FakeNotify.sent = []
    monkeypatch.setattr(dn, "Notify", FakeNotify)
    monkeypatch.setattr(dn, "context", _context())
    monkeypatch.setattr(dn, "choose_random_sprite", lambda: Path("/tmp/icon.png"))
    dn.desktop_notification("Manual Mode", "The bot has switched to manual mode.")
    assert FakeNotify.sent == [False]


def test_nothing_is_sent_when_notifications_are_off(monkeypatch):
    FakeNotify.sent = []
    monkeypatch.setattr(dn, "Notify", FakeNotify)
    monkeypatch.setattr(dn, "context", _context(enabled=False))
    dn.desktop_notification("Manual Mode", "x")
    assert FakeNotify.sent == []
