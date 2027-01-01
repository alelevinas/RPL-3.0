"""Tells the result streams that the server is stopping.

On SIGTERM uvicorn waits for the open responses before it runs the lifespan's shutdown, and a result
stream stays open while its submission waits. So it waited until it was killed, and a browser behind the
web server's proxy doesn't hear about a connection cut that way: it waited 45 seconds more in silence.
"""

import signal
import threading

_stopping = threading.Event()


def is_stopping() -> bool:
    return _stopping.is_set()


def notice_stop_signals() -> None:
    """Call it at startup, when uvicorn has already put its own handlers: they still run."""
    _stopping.clear()
    if threading.current_thread() is not threading.main_thread():
        return  # Python only allows it in the main thread. The tests' client starts the app in another one.
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, _noticing(signal.getsignal(signum)))


def _noticing(server_handler):
    def handle(signum, frame):
        _stopping.set()
        if callable(server_handler):
            server_handler(signum, frame)

    return handle
