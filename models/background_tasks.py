"""Lightweight Qt thread-pool runner for keeping search and bulk database work off the UI thread."""

from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _TaskSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(object)
    finished = Signal()


class _FunctionRunnable(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.setAutoDelete(False)
        self._fn = fn
        self.signals = _TaskSignals()

    def run(self):
        try:
            result = self._fn()
        except Exception as exc:
            self.signals.failed.emit(exc)
        else:
            self.signals.succeeded.emit(result)
        finally:
            self.signals.finished.emit()


class BackgroundTaskRunner(QObject):
    """Runs Python callables on a dedicated QThreadPool and delivers results on the UI thread."""

    def __init__(self, parent: Optional[QObject] = None, max_threads: int = 2):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._active: set[_FunctionRunnable] = set()

    def run(
        self,
        fn: Callable[[], Any],
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> None:
        task = _FunctionRunnable(fn)
        self._active.add(task)
        if on_success is not None:
            task.signals.succeeded.connect(on_success)
        if on_error is not None:
            task.signals.failed.connect(on_error)
        task.signals.finished.connect(lambda t=task: self._cleanup(t))
        self._pool.start(task)

    def _cleanup(self, task: _FunctionRunnable) -> None:
        self._active.discard(task)
        task.signals.deleteLater()

    def wait_all(self, timeout_ms: int = 5000) -> bool:
        return self._pool.waitForDone(timeout_ms)
