"""plancache: a cell's road plans shared between the server's processes: the same heights from the cache, one
process plans a cell while the others wait (not behind a less favoured one), stale locks, old runs pruned."""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grading  # noqa: E402
import plancache  # noqa: E402
import xproc  # noqa: E402
from test_grading import FakeMD  # noqa: E402
from test_roads import features, FRAME  # noqa: E402

KEY = (14, 4000, 6000)


class PlanCacheTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.environ[plancache.RUN_ENV] = "test"
        self.addCleanup(os.environ.pop, plancache.RUN_ENV, None)

    def grader(self, md, shared=True):
        g = grading.Grader(FRAME, md, lambda la, lo: 10.0 + 0.01 * np.asarray(la) * 0)
        if shared:
            g.shared = plancache.for_grader(self.dir, g, None, None)
        return g

    def test_other_process_reads_the_same_heights(self):
        f = features([[(-300, 20), (300, 20)], [(0, -300), (0, 300)]], ["residential", "secondary"])
        a = self.grader(FakeMD(f))
        la, lo, _ = FRAME.enu_to_geodetic(np.linspace(-200, 200, 50), np.linspace(-30, 60, 50), 0.0)
        za = a.apply(la, lo, np.zeros(50))
        md = FakeMD(f)
        b = self.grader(md)                     # (another process: its own Grader over the same cache)
        zb = b.apply(la, lo, np.zeros(50))
        self.assertEqual(md.calls, 0, "no road data fetched: the plans came from the cache")
        self.assertGreater(b.shared.stats["read"], 0)
        self.assertTrue(np.array_equal(za, zb))
        self.assertTrue(np.array_equal(self.grader(FakeMD(f), shared=False).apply(la, lo, np.zeros(50)), za),
                        "the same as without the cache")

    def test_complete_plans_kept_for_the_next_run(self):
        f = features([[(-300, 20), (300, 20)], [(0, -300), (0, 300)]], ["residential", "secondary"])
        la, lo, _ = FRAME.enu_to_geodetic(np.linspace(-200, 200, 50), np.linspace(-30, 60, 50), 0.0)
        za = self.grader(FakeMD(f)).apply(la, lo, np.zeros(50))
        os.environ[plancache.RUN_ENV] = "next"          # (a later server run: its own run folder, empty)
        md = FakeMD(f)
        b = self.grader(md)
        zb = b.apply(la, lo, np.zeros(50))
        self.assertEqual(md.calls, 0, "planned in the last run: read from the revisit cache")
        self.assertTrue(np.array_equal(za, zb))

    def test_incomplete_plans_not_kept(self):
        import revisit
        f = features([[(-300, 20), (300, 20)]], ["residential"])
        la, lo, _ = FRAME.enu_to_geodetic(np.linspace(-200, 200, 50), np.linspace(-30, 60, 50), 0.0)

        def faulty(la_, lo_):           # (an elevation download failed while planning)
            revisit.fault()
            return 10.0 + 0.0 * np.asarray(la_)
        g = grading.Grader(FRAME, FakeMD(f), faulty)
        g.shared = plancache.for_grader(self.dir, g, None, None)
        g.apply(la, lo, np.zeros(50))
        os.environ[plancache.RUN_ENV] = "next"
        md = FakeMD(f)
        self.grader(md).apply(la, lo, np.zeros(50))
        self.assertGreater(md.calls, 0, "planned again: the last run's plans were not complete")

    def test_a_plan_made_with_a_fault_says_so_to_who_reads_it(self):
        import revisit
        f = features([[(-300, 20), (300, 20)]], ["residential"])
        la, lo, _ = FRAME.enu_to_geodetic(np.linspace(-200, 200, 50), np.linspace(-30, 60, 50), 0.0)

        def faulty(la_, lo_):
            revisit.fault()
            return 10.0 + 0.0 * np.asarray(la_)
        a = grading.Grader(FRAME, FakeMD(f), faulty)
        a.shared = plancache.for_grader(self.dir, a, None, None)
        za = a.apply(la, lo, np.zeros(50))
        md = FakeMD(f)
        b = self.grader(md)                     # (another process: its own Grader over the same cache)
        f0 = revisit.faults()
        zb = b.apply(la, lo, np.zeros(50))
        self.assertEqual(md.calls, 0, "the one plan of this run, read")
        self.assertTrue(np.array_equal(za, zb))
        self.assertGreater(revisit.faults(), f0)

    def test_a_sound_plan_not_kept_says_nothing(self):
        """(not kept can mean only that another thread of its process met a fault: revisit.faults is process wide)"""
        import revisit
        plancache.PlanCache(self.dir, "s").store(KEY, [], [], [], [], persist=False)
        f0 = revisit.faults()
        self.assertEqual(plancache.PlanCache(self.dir, "s").load(KEY), ([], [], [], []))
        self.assertEqual(revisit.faults(), f0)

    def test_no_run_no_cache(self):
        os.environ.pop(plancache.RUN_ENV, None)
        self.assertIsNone(plancache.for_grader(self.dir, self.grader(FakeMD(None), False), None, None))

    def test_waits_for_an_equal_planner(self):
        c = plancache.PlanCache(self.dir, "s")
        state, mine = c.claim(KEY)
        self.assertEqual((state, mine), (None, True))
        other = plancache.PlanCache(self.dir, "s")
        got = []
        t = threading.Thread(target=lambda: got.append(other.claim(KEY)))
        t.start()
        time.sleep(0.3)
        self.assertEqual(got, [], "waiting")
        c.store(KEY, [], [], [], [])
        c.release(KEY)
        t.join(5)
        self.assertEqual(got[0][1], False)
        self.assertEqual(got[0][0], ([], [], [], []))
        self.assertEqual(other.stats["waited"], 1)

    def test_does_not_wait_behind_a_less_favoured_planner(self):
        c = plancache.PlanCache(self.dir, "s")
        with mock.patch.object(xproc, "PRIORITY", 5):
            self.assertEqual(c.claim(KEY), (None, True))
        t0 = time.monotonic()
        self.assertEqual(c.claim(KEY), (None, False), "plans it itself")
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_stale_lock_taken_over(self):
        c = plancache.PlanCache(self.dir, "s")
        self.assertEqual(c.claim(KEY), (None, True))
        lock = c._path(KEY) + ".lock"
        old = time.time() - xproc.STALE_S - 5
        os.utime(lock, (old, old))
        self.assertEqual(c.claim(KEY), (None, True))

    def test_failed_fetch_not_stored(self):
        class Failing:
            def cell(self, key, layers=None, kind=None):
                raise OSError("offline")
        g = self.grader(Failing())
        la, lo, _ = FRAME.enu_to_geodetic(np.array([0.0]), np.array([0.0]), 0.0)
        g.apply(la, lo, np.zeros(1))
        self.assertEqual(g.shared.stats["written"], 0)
        locks = [n for _r, _d, fs in os.walk(self.dir) for n in fs if n.endswith(".lock")]
        self.assertEqual(locks, [], "its lock released")

    def test_prune_old_runs(self):
        root = os.path.join(self.dir, "plans")
        for run in ("old", "new"):
            os.makedirs(os.path.join(root, run, "anchor", "sig"))
        old = time.time() - plancache.KEEP_S - 60
        for d in ("old", "old/anchor", "old/anchor/sig", "new", "new/anchor"):
            os.utime(os.path.join(root, d), (old, old))
        self.assertEqual(plancache.prune(root), 1)
        self.assertEqual(os.listdir(root), ["new"], "a run still writing (its newest folder) is kept")


class OneRunTest(unittest.TestCase):
    """A build's processes share their plans, under a name of their own, and leave nothing behind."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        was = os.environ.pop(plancache.RUN_ENV, None)
        self.addCleanup(lambda: os.environ.__setitem__(plancache.RUN_ENV, was) if was else os.environ.pop(plancache.RUN_ENV, None))

    def test_a_new_name_per_build_its_folder_gone_after(self):
        names = []
        for _ in range(2):
            with plancache.one_run(self.dir):
                names.append(os.environ[plancache.RUN_ENV])
                os.makedirs(os.path.join(self.dir, "plans", names[-1]))
            self.assertNotIn(plancache.RUN_ENV, os.environ)
            self.assertEqual(os.listdir(os.path.join(self.dir, "plans")), [])
        self.assertNotEqual(*names)

    def test_a_failed_build_leaves_nothing_either(self):
        with self.assertRaises(ValueError), plancache.one_run(self.dir):
            os.makedirs(os.path.join(self.dir, "plans", os.environ[plancache.RUN_ENV]))
            raise ValueError
        self.assertNotIn(plancache.RUN_ENV, os.environ)
        self.assertEqual(os.listdir(os.path.join(self.dir, "plans")), [])

    def test_a_killed_builds_folder_goes_by_its_process(self):
        # Stop kills the build (taskkill /F): one_run's end never comes, its folder is removed by the build's pid
        with plancache.one_run(self.dir):
            mine = os.environ[plancache.RUN_ENV]
        for run in (mine, "4321_1", "43210_1"):
            os.makedirs(os.path.join(self.dir, "plans", run, "r11"))
        self.assertEqual(plancache.drop_runs(self.dir, os.getpid()), 1)
        self.assertEqual(plancache.drop_runs(self.dir, 4321), 1)
        self.assertEqual(os.listdir(os.path.join(self.dir, "plans")), ["43210_1"], "another process's run stays")
        self.assertEqual(plancache.drop_runs(os.path.join(self.dir, "none"), 4321), 0)

    def test_a_name_set_by_hand_stays_with_its_folder(self):
        os.environ[plancache.RUN_ENV] = "mine"
        with plancache.one_run(self.dir):
            self.assertEqual(os.environ[plancache.RUN_ENV], "mine")
            os.makedirs(os.path.join(self.dir, "plans", "mine"))
        self.assertEqual(os.environ[plancache.RUN_ENV], "mine")
        self.assertEqual(os.listdir(os.path.join(self.dir, "plans")), ["mine"])

    def test_what_a_stopped_build_left_goes_at_a_later_one(self):
        left = os.path.join(self.dir, "plans", "stopped")
        os.makedirs(left)
        old = time.time() - plancache.KEEP_S - 60
        os.utime(left, (old, old))
        with plancache.one_run(self.dir):
            self.assertFalse(os.path.exists(left))


if __name__ == "__main__":
    unittest.main()
