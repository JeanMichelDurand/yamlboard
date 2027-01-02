"""``python -m yamlboard …`` in this process, answering each line of its input, a browser's port, with the TCP_NODELAY of the
connection its server has with it (``tests/test_listening.py``)."""

import gc
import os
import socket
import sys
import threading


def no_delay(peer: int) -> int | None:
    for s in [o for o in gc.get_objects() if issubclass(type(o), socket.socket)]:  # isinstance would wake lazy objects
        try:
            if s.family != socket.AF_UNIX and s.getpeername()[1] == peer:
                return s.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
        except OSError:  # the listening one, or one that has just closed
            continue
    return None


def answer() -> None:
    try:
        for line in sys.stdin:
            print("NO_DELAY", no_delay(int(line)), flush=True)
    finally:
        os._exit(0)  # the test that asked has ended, or was killed


if __name__ == "__main__":
    from yamlboard.cli import main

    threading.Thread(target=answer, daemon=True).start()
    sys.exit(main(sys.argv[1:]))
