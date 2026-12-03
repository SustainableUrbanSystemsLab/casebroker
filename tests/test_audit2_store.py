"""The part store's size count under many uploads at once (audit 2, finding 2)."""

from __future__ import annotations

import threading

from casebroker.partstore import PartStore


def test_chunks_arriving_while_the_store_is_being_counted_do_not_each_count_it_again(tmp_path):
    store = PartStore(tmp_path, reserve_bytes=0, max_bytes=10**9)
    first = store._usage_cached()
    store._usage_at -= 61                  # the cached count has gone stale
    walks, walking, go_on = [], threading.Event(), threading.Event()
    real = store.usage

    def slow_usage():
        walks.append(1)
        walking.set()
        go_on.wait(5)
        return real()

    store.usage = slow_usage
    walker = threading.Thread(target=store._usage_cached)
    walker.start()
    assert walking.wait(5)
    got = []
    others = [threading.Thread(target=lambda: got.append(store._usage_cached())) for _ in range(7)]
    for t in others:
        t.start()
    for t in others:
        t.join(5)
    # Answered from the old count while the walk was still running, not after it.
    assert got == [first] * 7 and len(walks) == 1
    go_on.set()
    walker.join(5)
    assert store._usage_cached() is not first and len(walks) == 1
