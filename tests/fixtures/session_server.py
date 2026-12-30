"""``streamlit run …`` in this process, answering each line of its input with how many sessions are alive
(``tests/test_sessions.py``)."""

import gc
import os
import sys
import threading


def answer() -> None:
    from streamlit.runtime import get_instance

    try:
        for _ in sys.stdin:
            for _ in range(2):  # what a collected session held may hold another
                get_instance()._session_mgr._session_storage._cache.expire()  # else only when the next reader leaves
                gc.collect()
            print("SESSIONS", sum(type(o).__name__ == "AppSession" for o in gc.get_objects()), flush=True)
    finally:
        os._exit(0)  # the test that asked has ended, or was killed


if __name__ == "__main__":
    from streamlit.web import cli

    threading.Thread(target=answer, daemon=True).start()
    cli.main(args=sys.argv[1:], prog_name="streamlit")
