"""The process-wide LLM rate limiter and the concurrency default."""
import threading

import pytest

from finsight.data.ratelimit import PROCESS_LIMITER, RateLimiter
from finsight.flow.deps import default_deps
from finsight.settings import Settings
from tests.flow_helpers import good_handler, llm_for


class Clock:
    def __init__(self):
        self.t, self.sleeps = 0.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def test_slots_are_spaced_by_the_rpm_and_the_first_is_immediate():
    c = Clock()
    lim = RateLimiter(c.now, c.sleep)
    assert lim.acquire(10) == 0
    assert lim.acquire(10) == pytest.approx(6.0) and lim.acquire(10) == pytest.approx(6.0)
    assert c.sleeps == [pytest.approx(6.0)] * 2
    c.t += 100                                                                   # idle for longer than the spacing: no wait, no burst credit
    assert lim.acquire(10) == 0 and lim.acquire(10) == pytest.approx(6.0)
    with pytest.raises(ValueError):
        lim.acquire(0)


def test_two_clients_share_one_budget_but_default_clients_do_not():
    c = Clock()
    shared = RateLimiter(c.now, c.sleep)
    a, _, _ = llm_for(good_handler, AGENTS_LLM_RPM=10)
    b, _, _ = llm_for(good_handler, AGENTS_LLM_RPM=10)
    a._limiter = b._limiter = shared
    a._attempt("m", "s", "u")
    b._attempt("m", "s", "u")                                                    # a different client (a different run) still waits its turn
    a._attempt("m", "s", "u")
    assert c.sleeps == [pytest.approx(6.0), pytest.approx(6.0)]
    x, _, sx = llm_for(good_handler, AGENTS_LLM_RPM=10)
    y, _, sy = llm_for(good_handler, AGENTS_LLM_RPM=10)
    assert x._limiter is not y._limiter                                          # a bare client has its own limiter, so tests stay independent


def test_threads_never_exceed_the_rate():
    """Eight threads, each making one call: the slots handed out are all distinct and at least 60/rpm apart."""
    stamps, lock = [], threading.Lock()
    c = Clock()

    def clock():
        with lock:
            return c.t

    def sleep(s):                                                                # the sleep is a no-op; the slot times are what we check
        pass

    lim = RateLimiter(clock, sleep)
    got = []

    def work():
        # reserve under the limiter's lock exactly as acquire does, and record the slot it granted
        w = lim.acquire(30)
        with lock:
            got.append(w)

    ts = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(round(w, 6) for w in got) == [pytest.approx(2.0 * i) for i in range(8)]       # 30 rpm -> 2 s apart, no two share a slot


def test_the_service_wires_the_process_limiter_into_every_run_client_and_runs_default_to_one():
    s = Settings(_env_file=None)
    assert s.AGENTS_MAX_CONCURRENT_RUNS == 1 and s.RUNS_MAX_PER_OWNER == 1
    deps = default_deps(settings=s)
    assert deps.llm._limiter is PROCESS_LIMITER
    assert default_deps(settings=s).llm._limiter is deps.llm._limiter           # a second run's client shares it
