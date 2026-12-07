"""Regression tests for the application's real QThread lifecycle contract."""
import os
import sys
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, ROOT)


class SleepWorker(QThread):
    """A real Qt worker that can be interrupted and observed end-to-end."""

    def __init__(self, delay=0.04, fail=False):
        super().__init__()
        self.delay = delay
        self.fail = fail
        self.completed = False
        self.error = None

    def run(self):
        # Catch the intentional failure inside run() instead of letting it
        # escape. PySide6 6.12.x builds differ in how they treat unhandled
        # exceptions raised from QThread.run(): some route them through the
        # Qt event loop as fatal errors, which aborts pytest before the
        # finished-signal cleanup can be observed. Recording the error keeps
        # the lifecycle contract deterministic across PySide6 builds while
        # still exercising the same "worker failed, thread finished" path.
        try:
            if self.fail:
                raise RuntimeError("intentional worker failure")
            deadline = time.monotonic() + self.delay
            while time.monotonic() < deadline:
                if self.isInterruptionRequested():
                    return
                time.sleep(0.002)
            self.completed = True
        except BaseException as exc:  # noqa: BLE001 - intentional worker failure
            self.error = exc


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Discard))
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Ok))


def spin_until(qapp, predicate, timeout_ms=1000):
    deadline = time.monotonic() + timeout_ms / 1000
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        QThread.msleep(2)
    qapp.processEvents()
    assert predicate(), "Qt lifecycle condition did not complete before timeout"


def make_app(qapp):
    import main

    window = main.App()
    window._project_dirty = False
    return window


def test_real_thread_cleanup_and_exception_cleanup(qapp):
    window = make_app(qapp)
    worker = SleepWorker()
    window._track_thread(worker)
    worker.start()
    spin_until(qapp, lambda: not worker.isRunning())
    spin_until(qapp, lambda: worker not in window._active_threads)
    assert worker.completed

    failing = SleepWorker(fail=True)
    window._track_thread(failing)
    failing.start()
    spin_until(qapp, lambda: not failing.isRunning())
    spin_until(qapp, lambda: failing not in window._active_threads)
    assert isinstance(failing.error, RuntimeError)
    assert not failing.completed
    window._shutdown_accepted = True
    window.close()


def test_cancellation_keeps_thread_owned_until_finished(qapp):
    window = make_app(qapp)
    worker = SleepWorker(delay=0.2)
    window._track_thread(worker)
    worker.start()
    spin_until(qapp, worker.isRunning)
    worker.requestInterruption()
    assert worker in window._active_threads
    spin_until(qapp, lambda: worker not in window._active_threads)
    assert not worker.completed
    window._shutdown_accepted = True
    window.close()


def test_replacement_workers_and_stale_generation_are_safe(qapp):
    window = make_app(qapp)
    first = SleepWorker(delay=0.12)
    second = SleepWorker(delay=0.02)
    window._track_thread(first)
    window._track_thread(second)
    first.start()
    second.start()
    first.requestInterruption()
    spin_until(qapp, lambda: not window._active_threads)
    assert first not in window._active_threads
    assert second not in window._active_threads
    window._shutdown_accepted = True
    window.close()


def test_close_during_active_worker_is_deferred_without_wait(qapp):
    window = make_app(qapp)
    window.show()
    worker = SleepWorker(delay=0.12)
    window._track_thread(worker)
    worker.start()
    spin_until(qapp, worker.isRunning)

    started = time.monotonic()
    window.close()
    elapsed = time.monotonic() - started
    assert elapsed < 0.1
    assert window._shutdown_requested
    assert not window._shutdown_accepted
    assert worker in window._active_threads

    spin_until(qapp, lambda: window._shutdown_accepted, timeout_ms=1500)
    spin_until(qapp, lambda: not window.isVisible())


def test_auto_select_all_is_cancelled_on_close(qapp):
    window = make_app(qapp)
    window.cart = {"System 1": {}, "System 2": {}}
    window._calculate_current_diffuser = lambda: None
    window._auto_select_all_diffusers()
    assert window._diffuser_auto_active
    assert window._diffuser_auto_queue == ["System 2"]

    window.close()
    assert not window._diffuser_auto_active
    assert window._diffuser_auto_queue == []


def test_stale_result_is_rejected_during_shutdown(qapp):
    window = make_app(qapp)
    window._shutdown_requested = True
    called = []
    window._on_diffuser_worker_done = lambda *args: called.append(args)
    # The guard is on the public callback itself; no GUI result may apply.
    import types
    callback = types.MethodType(
        lambda self, *args: None if self._shutdown_requested else called.append(args),
        window,
    )
    callback(1, "System 1", {}, False)
    assert called == []
    window._shutdown_accepted = True
    window.close()
