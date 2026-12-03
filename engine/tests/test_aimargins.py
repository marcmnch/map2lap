"""Hand-set danger zones on the installed racing line, checked through AC's INI."""
from concurrent.futures import Future
from configparser import ConfigParser
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from track import aicorrections, aihints, ailinestate, aimargins, fastlane, route_race


class SideMarginTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lane = self.folder / fastlane.FILE
        self.metres = np.array([0., 100., 200., 300.])
        path = np.column_stack((self.metres, self.metres*0))
        self.route = aicorrections.Route(path, [0., 0.], False)
        self.write(path, np.where(self.metres < 150, 6.6, 7.0))

    def write(self, path, widths, height=0., lane=None):
        points = np.zeros(len(path), fastlane.POINT)
        detail = np.zeros(len(path), fastlane.DETAIL)
        points["pos"][:, [0, 2]] = path
        points["pos"][:, 1] = height
        detail["left"] = detail["right"] = np.asarray(widths) / 2
        fastlane._write_lane(lane or self.lane, points, detail)

    def anchor(self, metre, level=0.):
        return dict(metre=metre, level=level, origin=self.route.origin,
                    context=self.route.context(metre).tolist())

    def margin(self, start=100., end=200., left=None, right=1., id="m1"):
        return dict(id=id, start=self.anchor(start), end=self.anchor(end), left=left, right=right)

    def render(self, *items):
        return aihints.render(self.lane, self.route.circuit, list(items), (self.route, self.metres), None)

    def scalar(self, kind, value, start=100, end=200, id="scalar"):
        return dict(id=id, start=self.anchor(start), end=self.anchor(end), kind=kind, value=value)

    def test_scalar_schema_and_positive_speed_limit(self):
        for kind, value in [("corner", 1.125), ("braking", 0), ("speedLimit", 72.5)]:
            self.assertIsNone(aimargins.problem([self.scalar(kind, value)]))
        for kind, value in [("speedLimit", 0), ("speedLimit", -1), ("braking", True),
                            ("corner", float("inf")), ("other", 1)]:
            self.assertTrue(aimargins.problem([self.scalar(kind, value)]))

    def test_scalar_overlap_preview_ini_and_removal_across_seam(self):
        self.square()
        older = self.scalar("corner", .85, 360, 40)
        newer = self.scalar("corner", 1., 380, 20, "override")
        brake = self.scalar("braking", .9, 360, 20, "brake")
        for corners, expected in [([older, newer], [(0,.05,1), (.05,.1,.85), (.9,.95,.85), (.95,1,1)]),
                                  ([older], [(0,.1,.85), (.9,1,.85)])]:
            result, preview = aihints.render_profile(self.lane, True, [brake, *corners],
                                                     (self.route, self.metres), None)
            ini = ConfigParser()
            ini.read_string(result.data.decode())
            for kind, prefix, sections in [("corner", "HINT", expected),
                                           ("braking", "BRAKEHINT", [(0,.05,.9), (.9,1,.9)])]:
                np.testing.assert_allclose(preview.scalars[kind], sections)
                names = [k for k in ini if k.startswith(prefix + "_")]
                self.assertEqual(names, [f"{prefix}_{i}" for i in range(len(sections))])
                for name, section in zip(names, sections):
                    np.testing.assert_allclose([ini[name].getfloat(k) for k in ("START","END","VALUE")], section)

    def test_sync_preserves_foreign_sections_and_comments_after_deleting_last_scalar(self):
        self.ready(self.metres)
        ini = self.folder / aihints.FILE
        foreign = b"; tuner notes\r\n[BRAKEHINT_0]\r\nSTART=0.89\r\nEND=1\r\nVALUE=0.8\r\n[OTHER]\r\nX=1 ; keep\r\n"
        ini.write_bytes(foreign)
        lane = self.lane.read_bytes()
        self.recipe(self.folder, self.scalar("braking", .9), self.scalar("speedLimit", 62, id="limit"))
        ailinestate.sync_hints(self.folder, False)
        installed = ini.read_bytes()
        self.assertIn(foreign, installed)
        self.assertIn(b"[BRAKEHINT_1]", installed)
        self.assertIn(b"[MAXSPEED_0]", installed)
        self.assertEqual("current", ailinestate.hints_state(self.folder, False)["state"])
        ini.write_bytes(installed.replace(b"START=", b"; keep this note\nSTART=", 2))
        self.recipe(self.folder)
        ailinestate.sync_hints(self.folder, False)
        self.assertEqual(ini.read_bytes().count(b"; keep this note"), 2)
        self.assertNotIn(b"[BRAKEHINT_1]", ini.read_bytes())
        self.assertNotIn(b"[MAXSPEED_0]", ini.read_bytes())
        self.assertEqual(lane, self.lane.read_bytes())

    def test_foreign_danger_can_share_an_ini_with_legacy_and_current_editor_sections(self):
        self.ready(self.metres)
        foreign = b"[DANGER_2]\r\nSTART=.7\r\nEND=.8\r\nLEFT=.6\r\nRIGHT=.6\r\n; hand tuned\r\n"
        legacy = b"[DANGER_0]\nSTART=0.100000000\nEND=0.300000000\nLEFT=0.50\nRIGHT=1.00\n"
        ini = self.folder / aihints.FILE
        ini.write_bytes(legacy + foreign)
        self.recipe(self.folder, self.margin())
        ailinestate.sync_hints(self.folder, False)
        self.assertIn(foreign, ini.read_bytes())
        self.assertNotIn(legacy, ini.read_bytes())
        self.recipe(self.folder)
        ailinestate.sync_hints(self.folder, False)
        self.assertEqual(ini.read_bytes(), foreign)

    def assertSections(self, result, expected):
        ini = ConfigParser()
        ini.read_string(result.data.decode("ascii"))
        self.assertEqual(ini.sections(), [f"DANGER_{i}" for i in range(len(expected))])
        for name, (start, end, left, right) in zip(ini.sections(), expected):
            self.assertAlmostEqual(ini[name].getfloat("START"), start, places=6)
            self.assertAlmostEqual(ini[name].getfloat("END"), end, places=6)
            self.assertEqual(ini[name]["LEFT"], f"{left:.2f}")
            self.assertEqual(ini[name]["RIGHT"], f"{right:.2f}")

    def test_render_returns_the_four_hint_fields(self):
        data, rejected, unplaced, spans = self.render(self.margin())
        self.assertTrue(data)
        self.assertEqual(({}, None, "m1"), (rejected, unplaced, spans[0].id))

    def test_only_the_marked_side_and_stretch_are_exported(self):
        self.assertSections(self.render(self.margin()), [[1/3, 2/3, 0., 1.]])

    def test_explicit_zero_clears_an_older_hint_but_off_preserves_it(self):
        older = self.margin(0, 300, left=.5, right=1., id="older")
        margin = self.margin(left=0., right=None)
        self.assertSections(self.render(older, margin), [[0, 1/3, .5, 1.], [1/3, 2/3, 0., 1.],
                                                       [2/3, 1, .5, 1.]])
        self.assertEqual(aimargins.problem([dict(margin, left=None)]), "Invalid danger zone value")

    def test_tolerance_rounds_to_zero_before_dropping_empty_sections(self):
        self.write(self.route.path, 5.)
        margin = self.margin(left=1e-7, right=None)
        self.assertIsNone(aimargins.problem([margin]))
        result = self.render(margin)
        self.assertSections(result, [])
        self.assertEqual(result.spans[0].left, 0.)

    def test_absent_or_unplaceable_zones_give_empty_bytes(self):
        self.assertEqual(self.render().data, b"")
        hints = aihints.render(self.lane, False, [self.margin()], None, "manual")
        self.assertEqual((hints.data, hints.unplaced), (b"", "manual"))

    def square(self, first=0):
        path = np.array([[0., 0.], [100., 0.], [100., 100.], [0., 100.]])
        self.route = aicorrections.Route(path, [0., 0.], True)
        self.metres = np.roll(np.arange(4)*100., -first)
        self.write(np.roll(path, -first, axis=0), 5.)

    def test_circuit_margin_across_start_finish_splits_at_zero(self):
        self.square()
        result = self.render(self.margin(380., 20., right=.75))
        self.assertSections(result, [[0., .05, 0, .75], [.95, 1., 0, .75]])

    def test_later_side_overrides_only_inside_its_stretch_and_off_keeps_the_earlier_value(self):
        self.write(self.route.path, 5.)
        first = self.margin(30, 120, left=.25, right=1.)
        later = self.margin(60, 90, left=None, right=.75, id="later")
        original = json.dumps(first)
        result = self.render(first, later)
        self.assertEqual(result.rejected, {})
        self.assertSections(result, [[.1, .2, .25, 1], [.2, .3, .25, .75], [.3, .4, .25, 1]])
        self.assertSections(self.render(first), [[.1, .4, .25, 1]])
        self.assertEqual(original, json.dumps(first))

    def test_wrapping_override_restores_the_previous_side_across_the_circuit_seam(self):
        self.square()
        older = self.margin(320, 80, left=.5, right=.75)
        later = self.margin(360, 40, left=0, right=None, id="later")
        self.assertSections(self.render(older, later), [[0., .1, 0., .75], [.1, .2, .5, .75],
                                                        [.8, .9, .5, .75], [.9, 1., 0., .75]])

    def test_unresolved_anchor_is_rejected_and_others_apply(self):
        self.write(self.route.path, 5.)
        bad = self.margin(30, 60, id="lost")
        bad["end"]["context"] = (np.array(bad["end"]["context"]) + [0, 20]).tolist()
        result = self.render(bad, self.margin())
        self.assertIn("Unresolved route anchor at route metre 60", result.rejected["lost"])
        self.assertSections(result, [[1/3, 2/3, 0, 1]])

    def test_anchor_on_the_deck_does_not_place_on_the_road_below(self):
        margin = dict(self.margin(), start=self.anchor(100, 7), end=self.anchor(200, 7))
        self.assertIn("Unresolved driving level", self.render(margin).rejected["m1"])
        self.write(self.route.path, 5., height=7)
        self.assertSections(self.render(margin), [[1/3, 2/3, 0, 1]])

    def test_empty_stretch_is_rejected(self):
        self.write(self.route.path, 5.)
        result = self.render(self.margin(100, 100))
        self.assertIn("Empty danger zone", result.rejected["m1"])
        self.assertSections(result, [])

    def test_circuit_lane_with_wrapping_route_metres(self):
        self.square(first=2)
        result = self.render(self.margin(380, 20))
        self.assertSections(result, [[.45, .55, 0, 1]])
        result = self.render(self.margin(190, 205))
        self.assertSections(result, [[0., .0125, 0, 1], [.975, 1., 0, 1]])

    def test_route_margin_is_clipped_to_the_lane(self):
        self.metres = np.array([50., 100., 200., 250.])
        self.write(np.column_stack((self.metres, self.metres*0)), 5.)
        result = self.render(self.margin(30, 100))
        self.assertSections(result, [[0., .25, 0, 1]])
        self.assertSections(self.render(self.margin(200, 270)), [[.75, 1., 0, 1]])
        self.assertIn("m1", self.render(self.margin(270, 300)).rejected)

    def test_open_route_accepts_either_anchor_order_and_writes_identical_ini(self):
        reverse = self.render(self.margin(109, 94, left=1., right=None))
        self.assertEqual(reverse.rejected, {})
        self.assertEqual(reverse.data, self.render(self.margin(94, 109, left=1., right=None)).data)
        self.assertSections(reverse, [[94/300, 109/300, 1, 0]])

    def test_margin_schema(self):
        margin = self.margin()
        self.assertIsNone(aimargins.problem([margin]))
        for items in [None, {}, [None], [dict(margin, id="")], [margin, margin],
                      [dict(margin, start={})], [dict(margin, end=None)]]:
            with self.subTest(items=items):
                self.assertEqual(aimargins.problem(items), "Invalid danger zone")
        for value in [True, -0.05, 1.05, .051, "0.5", float("nan")]:
            with self.subTest(value=value):
                self.assertEqual(aimargins.problem([dict(margin, right=value)]),
                                 "Invalid danger zone value")

    def test_recipe_reads_saved_margins(self):
        self.assertEqual(aimargins.recipe(self.folder), [])
        data = self.folder / "data"
        data.mkdir()
        margin = self.margin()
        (data / "map2lap.json").write_text(json.dumps({"edits": {"aiMargins": [margin]}}))
        self.assertEqual(aimargins.recipe(self.folder), [margin])

    def recipe(self, folder, *items):
        data = folder / "data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "map2lap.json").write_text(json.dumps({"edits": {"aiMargins": items}}))
        (folder / fastlane.ROUTE).write_text("anchor 0 0\n0 0\n300 0\n")

    def ready(self, metres):
        self.recipe(self.folder)
        ailinestate.record_ready(self.folder, "source", metres=metres)

    def test_publish_uses_candidate_metres_not_the_installed_record(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        candidate = self.folder / "candidate.ai"
        self.write(self.route.path, 6., lane=candidate)
        ailinestate.publish(self.folder, "recalculated", candidate, metres=self.metres + 40.004)
        ini = ConfigParser()
        ini.read(self.folder / aihints.FILE)
        self.assertAlmostEqual(ini["DANGER_0"].getfloat("START"), .2)
        self.assertEqual(ini["DANGER_0"].getfloat("LEFT"), 0.)
        self.assertEqual(ini["DANGER_0"].getfloat("RIGHT"), 1.)
        np.testing.assert_array_equal(ailinestate.lane_metres(self.folder, self.lane), self.metres + 40)
        self.assertEqual(ailinestate.hints_state(self.folder, False)["state"], "current")

    def test_publish_without_candidate_metres_cannot_reuse_the_installed_correspondence(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        candidate = self.folder / "candidate.ai"
        shutil.copy2(self.lane, candidate)
        ailinestate.publish(self.folder, "recalculated", candidate)
        self.assertEqual((self.folder / aihints.FILE).read_bytes(), self.render().data)
        self.assertEqual(ailinestate.hints_state(self.folder, False)["unplaced"], "recalculate")

    def test_save_carry_renders_after_the_record_is_staged(self):
        self.ready(self.metres + 40)
        staged = self.folder / "staged"
        self.recipe(staged, self.margin())
        with patch.object(ailinestate, "input_key", return_value="source"):
            state = ailinestate.carry(self.folder, staged / "new.kn5", False)
        self.assertEqual(state["status"], "ready")
        ini = ConfigParser()
        ini.read(staged / aihints.FILE)
        self.assertAlmostEqual(ini["DANGER_0"].getfloat("START"), .2)
        self.assertEqual(ini["DANGER_0"].getfloat("RIGHT"), 1.)

    def test_save_carry_keeps_metres_of_the_copied_lane_when_pending(self):
        self.ready(self.metres)
        staged = self.folder / "staged"
        self.recipe(staged, self.margin())
        with patch.object(ailinestate, "input_key", return_value="new geometry"):
            state = ailinestate.carry(self.folder, staged / "new.kn5", False)
        self.assertEqual(state["status"], "pending")
        np.testing.assert_array_equal(ailinestate.lane_metres(staged, staged / fastlane.FILE), self.metres)
        self.assertEqual((staged / aihints.FILE).read_bytes(), self.render(self.margin()).data)

    def test_save_carry_preserves_existing_and_missing_hints_while_ac_runs(self):
        self.ready(self.metres)
        staged = self.folder / "staged"
        self.recipe(staged, self.margin())
        source = self.folder / aihints.FILE
        target = staged / aihints.FILE
        with patch.object(ailinestate, "input_key", return_value="source"), patch.object(route_race, "ac_running", return_value=True):
            for installed in (b"[old]\r\n", b"", None):
                with self.subTest(installed=installed):
                    if installed is None:
                        source.unlink()
                    else:
                        source.write_bytes(installed)
                    target.write_bytes(b"from an earlier staged source")
                    ailinestate.carry(self.folder, staged / "new.kn5", False)
                    self.assertEqual(target.read_bytes() if target.exists() else None, installed)

    def test_sync_and_build_record_defer_installed_hints_while_ac_runs(self):
        self.ready(self.metres)
        ini = self.folder / aihints.FILE
        before = ini.read_bytes()
        self.recipe(self.folder, self.margin())
        with patch.object(route_race, "ac_running", return_value=True):
            for write in (lambda: ailinestate.sync_hints(self.folder, False),
                          lambda: ailinestate.record_ready(self.folder, "build", metres=self.metres)):
                with self.subTest(write=write):
                    ini.write_bytes(before)
                    write()
                    self.assertEqual(ini.read_bytes(), before)
            self.lane.unlink()
            ailinestate.mark_outdated(self.folder, "build", "missing lane")
            self.assertEqual(ini.read_bytes(), before)

    def test_publish_defers_the_whole_candidate_while_ac_runs(self):
        self.ready(self.metres)
        before = [(path, path.read_bytes()) for path in (
            self.lane, self.folder / aihints.FILE, self.folder / ailinestate.FILE)]
        candidate = self.folder / "candidate.ai"
        shutil.copy2(self.lane, candidate)
        with patch.object(route_race, "ac_running", return_value=True):
            with self.assertRaisesRegex(ValueError, "Close Assetto Corsa"):
                ailinestate.publish(self.folder, "recalculation", candidate, metres=self.metres + 40)
        self.assertTrue(candidate.is_file())
        for path, expected in before:
            self.assertEqual(path.read_bytes(), expected)

    def test_missing_saved_route_rejects_margins_and_preserves_the_lane(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        (self.folder / fastlane.ROUTE).unlink()
        installed = self.lane.read_bytes()
        result = ailinestate.sync_hints(self.folder, False)
        self.assertIn("Unresolved route anchor at route metre 100", result.rejected["m1"])
        self.assertEqual((self.folder / aihints.FILE).read_bytes(), self.render().data)
        self.assertEqual(self.lane.read_bytes(), installed)
        self.assertEqual(ailinestate.hints_state(self.folder, False)["state"], "current")

    def test_unreadable_route_geometry_leaves_the_ini_empty(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        for route in ("anchor 0 0\n", "unknown\n0 0\n300 0\n",
                      "anchor 0 0\n0 0\n0 0\n", "anchor 0 0\n0 0 0\n300 0 0\n",
                      "anchor 0 0\n0 0\nnan 0\n"):
            with self.subTest(route=route):
                (self.folder / fastlane.ROUTE).write_text(route)
                result = ailinestate.sync_hints(self.folder, False)
                self.assertIn("saved route unavailable", result.rejected["m1"])
                self.assertEqual(result.data, self.render().data)

    def test_outdated_record_keeps_metres_of_unchanged_lane(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        for message in (None, "failed to regenerate"):
            ailinestate.mark_outdated(self.folder, "changed inputs", message)
            np.testing.assert_array_equal(ailinestate.lane_metres(self.folder, self.lane), self.metres)
            self.assertEqual(ailinestate.hints(self.folder, False).data, self.render(self.margin()).data)
        self.write(self.route.path, 8.)
        ailinestate.mark_outdated(self.folder, "new inputs")
        self.assertIsNone(ailinestate.lane_metres(self.folder, self.lane))

    def test_legacy_record_without_metres_is_unplaced_recalculate(self):
        ailinestate.record_ready(self.folder, "legacy")
        self.recipe(self.folder, self.margin())
        record = self.folder / ailinestate.FILE
        legacy = json.loads(record.read_bytes())
        for data in (legacy, dict(legacy, metres=[0, 50]), {}):
            record.write_text(json.dumps(data))
            result = ailinestate.hints(self.folder, False)
            self.assertEqual(result.unplaced, "recalculate")
            self.assertEqual(result.data, self.render().data)

    def test_hand_replaced_lane_is_unplaced_manual_and_leaves_the_ini_empty(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        self.write(self.route.path, 6.6)
        result = ailinestate.sync_hints(self.folder, False)
        self.assertEqual(result.unplaced, "manual")
        self.assertEqual((self.folder / aihints.FILE).read_bytes(), self.render().data)

    def test_acceptance_right_margin_saved_while_ac_runs_reaches_the_next_race(self):
        from app import ailanejobs
        self.ready(self.metres)
        previous = (self.folder / aihints.FILE).read_bytes()
        checksum = ailinestate.checksum(self.lane)
        zones = [self.margin(), self.scalar("braking", .9)]
        expected = self.render(*zones).data
        staged = self.folder / "staged"
        self.recipe(staged, *zones)
        model = staged / "saved.kn5"
        model.touch()
        with patch.object(ailinestate, "input_key", return_value="source"):
            with patch.object(route_race, "ac_running", return_value=True):
                ailinestate.carry(self.folder, model, False)
            installed = self.folder / "installed"
            staged.rename(installed)
            ini = installed / aihints.FILE
            self.assertEqual(previous, ini.read_bytes())
            self.assertEqual("stale", ailinestate.hints_state(installed, False)["state"])
            def launch():
                self.assertEqual(expected, ini.read_bytes())
                return 200, {"ok": True}
            self.assertEqual((200, {"ok": True}), ailanejobs.race(installed / model.name, False, {}, launch))
            self.assertEqual(checksum, ailinestate.checksum(installed / fastlane.FILE))

    def post_lane(self, endpoint, body):
        """Call the Editor's installed-lane POST route using this test's model."""
        import server
        model = self.folder / "track.kn5"
        model.touch(exist_ok=True)
        handler = object.__new__(server.Handler)
        handler.path = "/api/editor/track/ai-line/" + endpoint
        handler._body = Mock(return_value=body)
        handler._own_page = Mock(return_value=True)
        handler._send = Mock()
        with (patch.object(server.trackview, "kn5_path", return_value=model),
              patch.object(server.trackedits, "changes", return_value=0),
              patch.object(server, "_play_blocker", return_value=None),
              patch.object(ailinestate, "input_key", return_value="source")):
            handler.do_POST()
        return handler._send.call_args.args

    def test_stale_hints_recalculate_defers_while_ac_runs(self):
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        ini = self.folder / aihints.FILE
        before = ini.read_bytes()
        for body in ({}, {"inputs": "source", "retry": True}):
            with self.subTest(body=body), patch.object(route_race, "ac_running", return_value=True):
                code, answer = self.post_lane("recalculate", body)
                self.assertEqual((200, "deferred"), (code, answer.get("status")))
                self.assertTrue(answer["message"])
                self.assertEqual(before, ini.read_bytes())

    def test_recalculate_only_syncs_stale_hints_and_checks_saved_inputs(self):
        from app import ailanejobs
        self.ready(self.metres)
        zones = [self.margin(), self.scalar("speedLimit", 72)]
        self.recipe(self.folder, *zones)
        ini = self.folder / aihints.FILE
        previous = ini.read_bytes()
        self.assertEqual((200, {"status": "superseded"}), self.post_lane("recalculate", {"inputs": "older"}))
        self.assertEqual(previous, ini.read_bytes())
        for body in ({}, {"inputs": "source"}):
            with self.subTest(body=body), patch.object(ailanejobs, "compute") as calculate:
                ini.write_bytes(previous)
                code, answer = self.post_lane("recalculate", body)
                self.assertEqual((200, "ready"), (code, answer.get("status")))
                self.assertEqual(self.render(*zones).data, ini.read_bytes())
                calculate.assert_not_called()

    def test_recalculate_with_unplaced_margins_calculates_once(self):
        from app import ailanejobs
        def worker(model, circuit, candidate):
            shutil.copy2(self.lane, candidate)
            return {"inputs": "source", "metres": self.metres.tolist()}
        for body in ({"retry": True, "inputs": "source"}, {}):
            self.ready(None)
            self.recipe(self.folder, self.margin())
            with self.subTest(body=body), patch.object(ailanejobs, "compute", side_effect=worker) as calculate:
                # A background Save update may reach the route after another Save made the line ready.
                self.assertEqual("ready", self.post_lane("recalculate", {"retry": False, "inputs": "source"})[1]["status"])
                calculate.assert_not_called()
                for _ in range(2):
                    response = self.post_lane("recalculate", body)
                    self.assertEqual("ready", response[1]["status"])
                calculate.assert_called_once()
                self.assertEqual(self.render(self.margin()).data, (self.folder / aihints.FILE).read_bytes())

    def test_race_clears_legacy_hints_without_rebuilding_the_lane(self):
        from app import ailanejobs
        self.ready(self.metres)
        ini = self.folder / aihints.FILE
        ini.write_bytes(b"[DANGER_0]\nSTART=0.000000000\nEND=1.000000000\nLEFT=0.50\nRIGHT=0.50\n")
        with patch.object(ailinestate, "input_key", return_value="source"), patch.object(ailanejobs, "compute") as calculate:
            def launch():
                self.assertEqual(b"", ini.read_bytes())
                return 200, {}
            self.assertEqual((200, {}), ailanejobs.race(self.folder / "track.kn5", False, {}, launch))
            calculate.assert_not_called()

    def test_race_start_never_migrates_unplaced_margins(self):
        from app import ailanejobs
        self.ready(None)
        self.recipe(self.folder, self.margin())
        with patch.object(ailinestate, "input_key", return_value="source"), patch.object(ailanejobs, "compute") as calculate:
            ini = self.folder / aihints.FILE
            ini.write_bytes(b"older hints")
            self.assertEqual((200, {}), ailanejobs.race(self.folder / "track.kn5", False, {}, lambda: (200, {})))
            self.assertEqual(self.render().data, ini.read_bytes())
            calculate.assert_not_called()

    def test_accepted_manual_race_clears_the_old_ini_without_calculating(self):
        from app import ailanejobs
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        self.write(self.route.path, 6.6)
        digest = ailinestate.checksum(self.lane)
        ini = self.folder / aihints.FILE
        ini.write_bytes(b"obsolete")
        choice = {"useInstalled": "source." + digest}
        with patch.object(ailinestate, "input_key", return_value="source"), patch.object(ailanejobs, "compute") as calculate:
            self.assertEqual((200, {}), ailanejobs.race(self.folder / "track.kn5", False, choice, lambda: (200, {})))
            self.assertEqual(self.render().data, ini.read_bytes())
            self.assertEqual(digest, ailinestate.checksum(self.lane))
            calculate.assert_not_called()

    def test_margin_only_recalculate_after_save_preserves_manual_line(self):
        from app import ailanejobs
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        self.write(self.route.path, 6.6)
        before = self.lane.read_bytes()
        for body in ({"inputs": "source", "retry": True}, {"retry": True}):
            with self.subTest(body=body), patch.object(ailanejobs, "compute") as calculate:
                code, result = self.post_lane("recalculate", body)
                self.assertEqual((200, "manual"), (code, result.get("status")))
                calculate.assert_not_called()
        self.assertEqual(before, self.lane.read_bytes())
        self.assertEqual(self.render().data, (self.folder / aihints.FILE).read_bytes())

    def test_recalculate_defers_if_ac_starts_before_installing_hints_or_lane(self):
        from app import ailanejobs
        self.ready(self.metres)
        self.recipe(self.folder, self.margin())
        ini = self.folder / aihints.FILE
        previous = ini.read_bytes()
        # AC can start between the initial check and the final filesystem write.
        with patch.object(route_race, "ac_running", side_effect=[False, True, True, True]):
            code, result = self.post_lane("recalculate", {})
        self.assertEqual((200, "deferred"), (code, result.get("status")))
        self.assertEqual(previous, ini.read_bytes())
        self.ready(None)
        self.recipe(self.folder, self.margin())
        reply = {"inputs": "source", "metres": self.metres.tolist()}
        def worker(model, circuit, candidate):
            shutil.copy2(self.lane, candidate)
            running.return_value = True
            return reply
        with (patch.object(route_race, "ac_running", return_value=False) as running,
              patch.object(ailanejobs, "compute", side_effect=worker)):
            code, result = self.post_lane("recalculate", {})
        self.assertEqual((200, "deferred"), (code, result.get("status")))
        self.assertEqual(previous, ini.read_bytes())
        self.assertIsNone(ailinestate.lane_metres(self.folder, self.lane))

    def test_margin_preview_reports_sections_and_rejections(self):
        self.ready(self.metres + 40)
        self.recipe(self.folder, self.margin(10, 20))
        later = self.margin(150, 220, right=.25, id="overlap")
        unresolved = self.margin(90, 110, id="off")
        unresolved["start"]["context"] = [[0, 100], [5, 100], [10, 100]]
        both = dict(unresolved, id="both", end=unresolved["start"])
        code, preview = self.post_lane("margins", {"aiMargins": [self.margin(), later, unresolved, both]})
        self.assertEqual(200, code)
        self.assertNotIn("auto", preview)
        np.testing.assert_allclose(preview["sections"], [[.2, 110/300, 0., 1.], [110/300, .6, 0., .25]])
        self.assertEqual({"start": .2, "end": 160/300}, preview["margins"]["m1"])
        np.testing.assert_allclose([preview["margins"]["overlap"][k] for k in ("start", "end")], [110/300, .6])
        self.assertNotIn("error", preview["margins"]["overlap"])
        self.assertAlmostEqual(70/300, preview["margins"]["off"]["end"])
        self.assertNotIn("start", preview["margins"]["off"])
        self.assertEqual({"error"}, preview["margins"]["both"].keys())
        self.assertIsNone(preview["unplaced"])
        self.assertEqual([self.margin(10, 20)], aimargins.recipe(self.folder))
        for invalid in ({}, {"aiMargins": [self.margin(right=.76)]}, []):
            code, error = self.post_lane("margins", invalid)
            self.assertEqual(400, code)
            self.assertIn("Invalid danger zone", error["error"])

    def test_margin_preview_refuses_a_lane_other_than_the_displayed_revision(self):
        from server_editor import _lane_revision
        self.ready(self.metres)
        current = _lane_revision(self.lane.stat())
        body = {"aiMargins": [self.margin()], "revision": current}
        self.assertEqual(200, self.post_lane("margins", body)[0])
        self.write(self.route.path, 8.)
        for remove in (False, True):
            if remove:
                self.lane.unlink()
            code, answer = self.post_lane("margins", body)
            self.assertEqual(409, code)
            self.assertTrue(answer["changed"])
            self.assertNotIn("sections", answer)

    def test_editor_can_request_installed_sample_metres_before_making_the_first_margin(self):
        self.ready(self.metres + 40)
        for expected in ((self.metres + 40).tolist(), None):
            code, preview = self.post_lane("margins", {"aiMargins": [], "withMetres": True})
            self.assertEqual(code, 200)
            self.assertEqual(preview["metres"], expected)
            self.write(self.route.path, 8.)  # Hand replacement breaks the link to the recorded samples.

    def test_preview_uses_draft_margins_for_legacy_and_manual_lines(self):
        self.ready(None)
        for state in ("recalculate", "manual"):
            if state == "manual":
                self.write(self.route.path, 6.6)
            for items in ([self.margin()], [self.scalar("braking", .9)], []):
                code, preview = self.post_lane("margins", {"aiMargins": items})
                self.assertEqual(200, code)
                self.assertEqual(state if items else None, preview["unplaced"])
                self.assertEqual({}, preview["margins"])
                if items:
                    self.assertEqual({"start": [100., 0.], "end": [200., 0.]}, preview["guideMarks"][items[0]["id"]])
                self.assertEqual(preview["sections"], [])

    @patch("generator.system.running", lambda exe: False)
    @patch("generator.system.trust_windows_certificates", lambda: None)
    def run_generator(self, name, *args, fingerprint="build", calculations=1):
        """Run the build CLI and its folder/recipe writers with a stand-in tile and KN5 in this test's AC."""
        import generator
        target = self.folder / "content/tracks" / name
        (target / "data").mkdir(parents=True, exist_ok=True)
        tile = Future()
        tile.set_result((0, 0, 0.))
        def convert(*_, prepare_output, **kwargs):
            path = Path(prepare_output(True, 1))
            path.touch()
            return path
        def sample(model, inputs, circuit, lane, log):
            path, origin = fastlane.read_route(model.parent)
            route = aicorrections.Route(path, origin, circuit)
            self.write(path, 6., lane=lane)
            return {}, route.metres
        points = [(0, 0), (0, .002)]
        with (patch.object(sys, "argv", ["generator", "--name", name, "--cache-gb", "0", *args, "--", "0,0", "0,.002"]),
              patch.object(generator, "ROOT", str(self.folder)),
              patch.object(generator.overturebuild, "choose", return_value=(generator.overturebuild.RELEASE, "test")),
              patch.object(generator.make_track_folder, "AC", str(self.folder)),
              patch.object(generator, "route", return_value=(points, 220)),
              patch.object(generator, "extend", return_value=[]),
              patch.object(generator, "road_rules", return_value={"country": "", "left_hand": False, "mph": False}),
              patch.object(generator, "corridor_tiles", return_value=[(0, 0)]),
              patch.object(generator.parallel, "pool") as pool,
              patch.object(generator.make_obj, "main", return_value=(0, 0, 0, [])),
              patch.object(generator.gates, "build", return_value=None),
              patch.object(generator.farview, "build", return_value=None),
              patch.object(generator, "where", return_value=("", "")),
              patch.object(generator.settings, "load", return_value={"debug_app": False}),
              patch.object(generator.make_track_folder, "make", return_value=target),
              patch.object(generator.obj_to_kn5, "convert", side_effect=convert),
              patch.object(fastlane, "lane_inputs"), patch.object(ailinestate, "fingerprint", return_value=fingerprint),
              patch.object(fastlane, "calculate", side_effect=sample) as calculate, patch.object(generator.mapcache, "trim")):
            pool.return_value.__enter__.return_value.submit.return_value = tile
            generator.main()
            self.assertEqual(calculations, calculate.call_count)
        return target

    def test_rebuild_reuses_verified_lane_and_updates_hints(self):
        from app import mytracks
        folder = self.run_generator("existing")
        lane = (folder / fastlane.FILE).read_bytes()
        self.route = aicorrections.Route(*fastlane.read_route(folder), False)
        mytracks.save(folder, {**mytracks.load(folder), "edits": {"aiMargins": [self.scalar("corner", .85)]}})
        self.run_generator("existing", "--ai-source", "existing", calculations=0)
        self.assertEqual(lane, (folder / fastlane.FILE).read_bytes())
        self.assertEqual(ailinestate.status(folder, "build")["status"], "ready")
        ini = ConfigParser()
        ini.read(folder / aihints.FILE)
        self.assertEqual(.85, ini["HINT_0"].getfloat("VALUE"))

    def test_rebuild_recalculates_changed_geometry_or_unverified_lane(self):
        folder = self.run_generator("existing")
        self.run_generator("existing", fingerprint="other")
        path = folder / fastlane.FILE
        path.write_bytes(path.read_bytes() + b"manually changed")
        self.run_generator("existing", fingerprint="other")
        metadata = folder / ailinestate.FILE
        for fields in ({"recorded": True}, {"code": 0}, {"metres": []}, {"status": "failed"}):
            with self.subTest(fields=fields):
                record = json.loads(metadata.read_bytes())
                metadata.write_text(json.dumps(record | fields), encoding="utf-8")
                self.run_generator("existing", fingerprint="other")

    def test_copy_rebuild_resolves_hint_recipe_on_the_new_lane(self):
        import server
        from app import mytracks
        source = self.run_generator("source")
        self.route = aicorrections.Route(*fastlane.read_route(source), False)
        margins = [self.margin(), self.scalar("corner", .85)]
        mytracks.save(source, {**mytracks.load(source), "edits": {"aiMargins": margins}})
        handler = object.__new__(server.Handler)
        handler.path = "/api/rebuild"
        handler._body = Mock(return_value={"name": "source", "copy": True})
        handler._send = Mock()
        with (patch.object(server.settings, "ac_path", return_value=str(self.folder)),
              patch.object(server, "start_build", return_value=(200, {"ok": True})) as start):
            handler.do_POST()
        handler._send.assert_called_once_with(200, {"ok": True})
        self.assertEqual("source", start.call_args.kwargs.get("ai_source"))
        target = self.run_generator(start.call_args.args[0], "--ai-source", start.call_args.kwargs["ai_source"])
        self.assertEqual({"aiMargins": margins}, mytracks.load(target)["edits"])
        ini = ConfigParser()
        ini.read(target / aihints.FILE)
        self.assertEqual(ini.sections(), ["DANGER_0", "HINT_0"])
        self.assertAlmostEqual(ini["HINT_0"].getfloat("START"), 100 / self.route.length)
        self.assertAlmostEqual(ini["HINT_0"].getfloat("END"), 200 / self.route.length)
        self.assertEqual(ini["HINT_0"].getfloat("VALUE"), .85)

    def test_generator_defers_removing_installed_ini_while_ac_runs(self):
        hints = self.folder / "content/tracks/existing" / aihints.FILE
        hints.parent.mkdir(parents=True)
        hints.write_bytes(b"installed hints")
        with patch.object(route_race, "ac_running", return_value=True):
            self.run_generator("existing")
        self.assertEqual(b"installed hints", hints.read_bytes())

    def test_hints_state_current_and_stale(self):
        self.ready(self.metres)
        def state():
            return ailinestate.hints_state(self.folder, False)
        self.assertEqual(state(), dict(state="current", unplaced=None, rejected={}))
        self.recipe(self.folder, self.margin())
        self.assertEqual(state(), dict(state="stale", unplaced=None, rejected={}))
        ailinestate.sync_hints(self.folder, False)
        self.assertEqual(state()["state"], "current")
        self.recipe(self.folder)
        self.assertEqual(ailinestate.sync_hints(self.folder, False).data, self.render().data)
        self.write(self.route.path, 5.)
        (self.folder / aihints.FILE).unlink()
        self.assertEqual(state()["state"], "current")


if __name__ == "__main__":
    unittest.main()
