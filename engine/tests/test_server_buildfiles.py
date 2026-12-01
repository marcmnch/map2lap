"""The generator page's "Delete" of the build files: only out/tracks goes, and never during a build."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ENGINE)
sys.path.insert(0, os.path.abspath(os.path.join(ENGINE, "..", "src")))

import server  # noqa: E402


class BuildFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        for rel, size in ((("out", "tracks", "a", "obj", "t.obj"), 100), (("out", "tracks", "b.json"), 20),
                          (("out", "compare", "x.json"), 7), (("cache", "m.bin"), 5), (("settings.json",), 3)):
            p = os.path.join(self.root, *rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"x" * size)
        for patch in (mock.patch.object(server, "ROOT", self.root), mock.patch.dict(server.job, state="idle")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_size_counts_out_tracks_alone(self):
        self.assertEqual(server.build_files_bytes(), 120)

    def test_delete_takes_out_tracks_and_nothing_else(self):
        self.assertEqual(server.clear_build_files(), (200, {"bytes": 0}))
        self.assertFalse(os.path.exists(os.path.join(self.root, "out", "tracks")))
        for rel in (("out", "compare", "x.json"), ("cache", "m.bin"), ("settings.json",)):
            self.assertTrue(os.path.exists(os.path.join(self.root, *rel)), rel)
        self.assertFalse(server.running["clearing"])

    def test_not_during_a_build(self):
        for state in ("running", "stopping"):
            server.job["state"] = state
            self.assertEqual(server.clear_build_files()[0], 409)
        self.assertEqual(server.build_files_bytes(), 120)

    def test_no_build_files_is_no_error(self):
        self.assertEqual(server.clear_build_files()[0], 200)
        self.assertEqual(server.clear_build_files(), (200, {"bytes": 0}))
        self.assertEqual(server.build_files_bytes(), 0)


class EndedBuild:
    """A build of track "t" by process 1 that ends with exit code 1: its half track in AC, its work folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.half = os.path.join(self.root, "ac", "content", "tracks", "t")
        self.work = os.path.join(self.root, "out", "tracks", "t")
        for folder in (self.half, self.work):
            os.makedirs(folder)
        failing = mock.Mock(stdout=[], pid=1, wait=mock.Mock(return_value=1))
        for patch in (mock.patch.object(server, "ROOT", self.root), mock.patch.dict(server.job, state="running", log=[]),
                      mock.patch.object(server, "MARK", os.path.join(self.root, "out", "mark.json")),
                      mock.patch.object(server.settings, "ac_path", return_value=os.path.join(self.root, "ac")),
                      mock.patch.object(server.subprocess, "Popen", return_value=failing)):
            patch.start()
            self.addCleanup(patch.stop)

    def plans(self, *runs):
        """The shared plans' folder with the run folders runs."""
        root = os.path.join(self.root, "cache", "plans")
        for run in runs:
            os.makedirs(os.path.join(root, run, "r11"))
        return root


class FailedBuildTest(EndedBuild, unittest.TestCase):
    def test_its_half_track_goes_and_its_work_folder_unless_kept(self):
        server.run_build([], "t", False, 0.0)
        self.assertEqual("error", server.job["state"])
        self.assertFalse(os.path.exists(self.half))
        self.assertTrue(os.path.exists(self.work))      # (Keep build files on)
        os.makedirs(self.half)
        server.run_build([], "t", True, 0.0)
        self.assertFalse(os.path.exists(self.half))
        self.assertFalse(os.path.exists(self.work))

    def test_a_whole_track_of_a_build_before_stays(self):
        with open(os.path.join(self.half, "t.kn5"), "wb"):
            pass
        os.utime(os.path.join(self.half, "t.kn5"), (1000.0, 1000.0))
        server.run_build([], "t", True, 2000.0)
        self.assertTrue(os.path.exists(os.path.join(self.half, "t.kn5")))

    def test_its_shared_plans_go(self):
        # a build ended from outside (killed) never removes its plan folder itself (plancache.one_run)
        root = self.plans("1_100", "2_100")
        server.run_build([], "t", False, 0.0)
        self.assertEqual(os.listdir(root), ["2_100"], "another build's plans stay")


class StoppedBuildTest(EndedBuild, unittest.TestCase):
    """Stop leaves nothing behind: no half track, no plans, and no build files even while they are kept (the user,
    2026-12-01: "ich dachte wenn ich Build Stop klicke, bleibt gar nichts übrig")."""

    def setUp(self):
        super().setUp()
        server.job["state"] = "stopping"            # (/api/stop, while it ran)

    def test_its_half_track_goes_and_its_work_folder_unless_kept(self):
        root = self.plans("1_100")
        server.run_build([], "t", False, 0.0)           # (Keep build files on)
        self.assertEqual("stopped", server.job["state"])
        for gone in (self.half, self.work, os.path.join(root, "1_100")):
            self.assertFalse(os.path.exists(gone), gone)

    def test_its_shared_plans_go(self):
        root = self.plans("1_100", "2_100")
        server.run_build([], "t", True, 0.0)
        self.assertEqual(os.listdir(root), ["2_100"])


class InterruptedBuildTest(EndedBuild, unittest.TestCase):
    """Map2Lap closed halfway through a build: the next start tidies up after it."""

    def test_its_shared_plans_go(self):
        root = self.plans("7_100", "2_100")
        os.makedirs(os.path.dirname(server.MARK), exist_ok=True)
        with open(server.MARK, "w", encoding="utf-8") as f:
            f.write('{"name": "t", "clean": false, "started": 0.0, "pid": 7}')
        with mock.patch.object(server.system, "is_python", return_value=False):
            server.tidy_interrupted()
        self.assertEqual(os.listdir(root), ["2_100"])
        self.assertFalse(os.path.exists(self.half))
        self.assertTrue(os.path.exists(self.work), "kept, as asked: only Stop takes them anyway")


if __name__ == "__main__":
    unittest.main()
