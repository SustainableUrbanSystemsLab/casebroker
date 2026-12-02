"""2026-12-02, the live broker: twice in one evening it answered a 404 for an unknown path in
0.3 s while /healthz, / and every node call hung until the proxy's 60 s 504 -- every request
thread waiting on something, for an hour, and nothing in the log said what. SIGUSR1 now prints
every thread's stack to stderr (the container log) and the broker carries on:

    docker kill -s USR1 casebroker && docker logs --tail 400 casebroker
"""

import os
import signal
import subprocess
import sys

import pytest


@pytest.mark.skipif(not hasattr(signal, "SIGUSR1"), reason="no SIGUSR1 on this platform")
def test_sigusr1_dumps_every_thread_and_the_broker_survives():
    code = (
        "import os, signal, threading, time\n"
        "import casebroker.app\n"
        "threading.Thread(target=lambda: time.sleep(5), name='stuck', daemon=True).start()\n"
        "os.kill(os.getpid(), signal.SIGUSR1)\n"
        "time.sleep(0.5)\n"
        "print('alive')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         env={**os.environ, "CASEBROKER_PUSH": "0"})
    # Without the handler SIGUSR1's default action ends the process: no 'alive', rc -10.
    assert out.returncode == 0 and "alive" in out.stdout, (out.returncode, out.stderr[-2000:])
    # all_threads: the main thread ("Current thread 0x…") AND the sleeping one ("Thread 0x…").
    assert out.stderr.count("hread 0x") >= 2, out.stderr[-2000:]
    assert "time.sleep" in out.stderr or 'File "<string>"' in out.stderr, out.stderr[-2000:]
