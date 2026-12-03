"""Place our shipped scenery, save it, transfer it without caches, and save again with native trees and lights intact."""
from pathlib import Path
import shutil
import sys
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_trackcopy import Base
from app import builtinobjects, modeltrees, objectlibrary, trackedits, trackcopy, trackview
from scenery import treefx
from track import kn5, objectlist


class WorkflowTest(Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(objectlibrary, "ROOT", self.ac)
        patch.start(); self.addCleanup(patch.stop)
        Path(self.ac, "assets").mkdir()
        Path(self.ac, "assets/builtin-objects.json").write_text('{"version":1}', encoding="utf-8")

    def add(self, species):
        meta = next(a for a in builtinobjects.catalogue(self.ac) if a["builtin"]["name"] == species)
        now = trackedits.load(self.ac, self.name)
        result = trackedits.model(self.ac, self.name, {"base": now["base"], "revision": now["revision"], "model": meta["id"], "at": [20, 0, 5]})
        return result["model"]

    def keep(self, models, placed=(), deleted=(), object_sorts=()):
        now = trackedits.load(self.ac, self.name)
        return trackedits.save_telling(self.ac, self.name, {"base": now["base"], "revision": now["revision"], "id": "builtins",
            "deleted": list(deleted), "models": models, "placed": list(placed), "object_sorts": list(object_sorts)})

    def test_tree_is_drawn_via_native_lods_and_moves_with_the_same_model_matrix(self):
        instance = self.add("spruce")
        pose = {"id": instance["id"] + "#0", "x": 3, "y": 2, "z": -1, "turn": 90, "scale": 1.5}
        delta = self.keep([instance], [pose])["treefx"]
        self.assertEqual([instance["id"] + "#0"], list(delta["trees"]))
        np.testing.assert_allclose(delta["trees"][instance["id"] + "#0"]["pos"], [23, 2, 4])
        self.assertEqual([], delta["gone"])
        view = trackview.index(self.ac, self.name)
        self.assertEqual(1, view["treefx"])
        trees = trackview.treefx(self.ac, self.name)
        self.assertEqual([instance["id"] + "#0"], trees["ids"])
        np.testing.assert_allclose(trees["pos"], [23, 2, 4])
        self.assertEqual([90], trees["angle"])
        self.assertEqual([1.5], trees["size"])
        self.assertEqual([600, 700, 800], [l["distance"] for l in trackview.treefx_model(self.ac, self.name, trees["models"][0])["lods"]])
        self.assertFalse(any("m2l_model" in m["name"] for m in view["meshes"]))
        self.assertEqual({"trees": {}, "gone": [instance["id"] + "#0"]}, self.keep([])["treefx"])

    def test_library_tree_spacing_restores_native_instances_after_save(self):
        first, second = self.add('spruce'), self.add('spruce')
        self.keep([first, second])
        def spacing(distance):
            now = trackedits.load(self.ac, self.name)
            setting = trackedits.tree_spacing(self.ac, self.name, {**now, 'distance': distance, 'targets': None})['tree_spacing']
            trackedits.save(self.ac, self.name, {**now, 'id': f'spacing{distance}', 'tree_spacing': setting})
            return setting
        self.assertEqual(len(spacing(3)['hidden']), 1)
        trackcopy.save(self.ac, self.name)
        def lines():
            return [t for line in Path(self.root, 'extension/trees/trees.txt').read_text().splitlines() if (t := treefx.parse(line))]
        self.assertEqual(len(lines()), 1)
        trackedits.clear(self.name)
        spacing(0)
        trackcopy.save(self.ac, self.name)
        self.assertEqual(len(lines()), 2)

    def test_native_tree_survives_cache_free_transfer_without_duplicate_lines_or_kn5_geometry(self):
        instance = self.add("olive")
        self.keep([instance])
        trackcopy.save(self.ac, self.name, "native_tree", "Native tree")
        target = Path(self.ac, "content/tracks/native_tree")
        model_name = modeltrees.named(instance["asset"])
        self.assertTrue((target / "extension/trees" / (model_name + ".bin")).is_file())
        license = target / "data/map2lap_models/assets" / instance["asset"] / "LICENSE.txt"
        self.assertIn("Copyright (c) 2026 zabooz", license.read_text(encoding="utf-8"))
        for relative in ("cache", "out"):
            path = Path(self.ac, relative).resolve()
            self.assertTrue(path.is_relative_to(Path(self.ac).resolve()))
            shutil.rmtree(path, ignore_errors=True)
        Path(self.ac, "assets/builtin-objects.json").unlink()
        self.assertEqual(1, trackview.index(self.ac, "native_tree")["treefx"])
        trackcopy.save(self.ac, "native_tree", "native_again", "Native again")
        copied = Path(self.ac, "content/tracks/native_again")
        lines = [t for line in (copied / "extension/trees/trees.txt").read_text().splitlines() if (t := treefx.parse(line))]
        self.assertEqual([model_name], [t["model"] for t in lines])
        saved = kn5.scan(copied / "native_again.kn5")
        self.assertFalse(any("m2l_model" in m["name"] for m in saved["meshes"]))
        self.assertIn("LIST_0 = trees/trees.txt", (copied / "extension/map2lap_ground.ini").read_text())

    def test_placed_lamp_writes_real_night_light_config_and_only_solid_collision(self):
        instance = self.add("streetlight")
        self.keep([instance])
        trackcopy.save(self.ac, self.name, "lamp", "Lamp")
        target = Path(self.ac, "content/tracks/lamp")
        saved = kn5.scan(target / "lamp.kn5")
        lamp = next(i for i, m in enumerate(saved["materials"]) if any(p[0] == "m2lLamp" and p[1] == 1 for p in m.props))
        self.assertTrue(any(m["name"].startswith("1WALL_m2l_model_") for m in saved["meshes"]))
        self.assertFalse(any(m["name"].startswith("1WALL_") and m["material"] == lamp for m in saved["meshes"]))
        config = (target / "extension/map2lap_ground.ini").read_text()
        self.assertIn(saved["materials"][lamp].name, config)
        self.assertIn("[LIGHT_SERIES_...]", config)
        self.assertIn("NIGHT_SMOOTH", config)

    def test_delete_all_can_name_a_library_tree_even_though_it_has_no_kn5_faces(self):
        instance = self.add("spruce")
        self.keep([instance])
        path, scan, objects = trackedits.context(self.ac, self.name, trackedits.load(self.ac, self.name)["base"])
        self.assertIn("Spruce", trackview.counts_of(scan, objects)[1])
        self.keep([instance], object_sorts=["Spruce"])
        trackcopy.save(self.ac, self.name, "gone", "Gone")
        lines = Path(self.ac, "content/tracks/gone/extension/trees/trees.txt").read_text()
        self.assertFalse(any(treefx.parse(line) for line in lines.splitlines()))

    def test_a_treefx_package_cannot_promise_mesh_collision_that_treefx_does_not_write(self):
        meta = next(a for a in builtinobjects.catalogue(self.ac) if a["builtin"]["name"] == "spruce")
        now = trackedits.load(self.ac, self.name)
        with self.assertRaises((trackedits.Invalid, ValueError)):
            trackedits.model(self.ac, self.name, {"base": now["base"], "revision": now["revision"], "model": meta["id"], "at": [20, 0, 5], "collision": "mesh"})

    def test_a_mixed_group_keeps_native_trees_and_ordinary_rocks_in_one_draft(self):
        library = {a["builtin"]["name"]: a for a in builtinobjects.catalogue(self.ac)}
        now = trackedits.load(self.ac, self.name)
        result = trackedits.model(self.ac, self.name, {"base": now["base"], "revision": now["revision"], "instances": [
            {"model": library[species]["id"], "at": [20 + k, 0, 5], "turn": 30, "scale": 1.2}
            for k, species in enumerate(("spruce", "shrub", "rock_0"))]})
        self.keep(result["models"], result["placed"])
        view = trackview.index(self.ac, self.name)
        self.assertEqual(3, len(view["models"]))
        self.assertEqual(2, view["treefx"])
        self.assertEqual(2, len(trackview.treefx(self.ac, self.name)["ids"]))
        self.assertTrue(any("m2l_model" in m["name"] for m in view["meshes"]))

    def test_rebuilding_with_no_parking_removes_the_generated_bank_and_keeps_other_assets(self):
        from app import parkedmodels, trackmodels
        part = Path(self.ac, "t_2_1.obj")
        tile = objectlist.TileList()
        tile.parked = [{"at": [5, 0, 0], "key": "p1_ford_a", "basis": np.eye(3).ravel().tolist()}]
        tile.save(part)
        parkedmodels.finish_build(self.kn5, [part])
        root = Path(self.root)
        unrelated = root / trackmodels.BUNDLE / "assets" / ("a" * 64)
        unrelated.mkdir()
        objectlist.TileList().save(part)
        parkedmodels.finish_build(self.kn5, [part])
        self.assertTrue(unrelated.is_dir())
        self.assertFalse((root / trackmodels.BUNDLE / "compiled.json").exists())
        self.assertFalse((root / parkedmodels.FOLDER / "models.kn5").exists())
        self.assertNotIn(parkedmodels.SCRIPT, (root / "extension/ext_config.ini").read_text())

    def test_generated_cars_can_be_copied_thinned_and_restored_after_transfer(self):
        from app import parkedmodels, trackmodels
        part = Path(self.ac, "t_2_1.obj")
        tile = objectlist.TileList()
        # A curb facing east on a 7% grade, as on Royal View Road.
        tilt = np.arctan(.07)
        c, s = np.cos(tilt), np.sin(tilt)
        basis = [0, -s, c, 0, c, s, -1, 0, 0]
        tile.parked = [{"at": [x, 1, -6], "basis": basis, "key": "p1_zenvo_a", "paint": "Silver"} for x in (4, 8)]
        tile.save(part)
        parkedmodels.finish_build(self.kn5, [part])
        now = trackedits.load(self.ac, self.name)
        first, second = now["models"]
        _, meta = trackmodels.resolve(self.ac, self.name, first["asset"])
        self.assertIn("Silver", meta["name"])
        template = trackedits.copy_template(self.ac, self.name, {**now, "object": first["id"] + "#0"})
        copied = trackedits.copy_template(self.ac, self.name, {**now, **template, "at": [12, 1, -6]})
        self.assertEqual(basis, copied["model"]["basis"])
        pose = {"id": second["id"] + "#0", "x": -2, "y": 2, "z": 4, "turn": 90, "scale": 1.5}
        self.keep([first, second, copied["model"]], [pose, *copied["placed"]])
        now = trackedits.load(self.ac, self.name)
        targets = [first["id"] + "#0"]
        thinning = trackedits.car_density(self.ac, self.name, {**now, "percent": 0, "targets": targets})
        trackedits.save(self.ac, self.name, {**now, **thinning, "id": "thin"})
        target = Path(self.ac, "content/tracks/travelling")
        trackcopy.save(self.ac, self.name, "travelling", "Travelling")

        def check(folder, count):
            script = (folder / "extension" / parkedmodels.SCRIPT).read_text()
            rows = script.split("[[\n")[1].split("\n]]")[0].splitlines()
            self.assertEqual(count, len(rows))
            self.assertEqual({"0"}, {row.split()[0] for row in rows})
            transforms = [np.array(row.split()[1:], float).reshape(4, 3) for row in rows]
            moved = next(m for m in transforms if np.allclose(m[3], [6, 3, -2]))
            right, up, forward = np.reshape(basis, (3, 3)).T
            np.testing.assert_allclose(moved[:3], 1.5 * np.array([-forward, up, right]), atol=1e-6)
            copy = next(m for m in transforms if np.allclose(m[3], [12, 1, -6]))
            np.testing.assert_allclose(copy[:3], np.reshape(basis, (3, 3)).T)
            saved = kn5.scan(folder / (folder.name + ".kn5"))
            proxies = [m for m in saved["meshes"] if "m2l_model" in m["name"]]
            self.assertEqual(24 * count, sum(m["indices"] // 3 for m in proxies))
            self.assertTrue(all(not m["renderable"] for m in proxies))
            from scenery import parkedcars
            corners = parkedcars.corners(parkedcars.bounds("p1_zenvo_a")) @ moved[:3] + moved[3]
            with (folder / (folder.name + ".kn5")).open("rb") as stream:
                vertices = np.concatenate([kn5.mesh_arrays(stream, m)[0]["pos"] for m in proxies])
            for point in corners:
                self.assertLess(np.linalg.norm(vertices - point, axis=1).min(), 1e-5)
            self.assertEqual(1, len(list((folder / "data/map2lap_models/assets").iterdir())))

        check(target, 2)
        for directory in ("out", "cache"):
            shutil.rmtree(Path(self.ac, directory), ignore_errors=True)
        now = trackedits.load(self.ac, "travelling")
        self.assertEqual(3, len(now["models"]))
        self.assertEqual(targets, now["car_density"]["hidden"])
        restored = trackedits.car_density(self.ac, "travelling", {**now, "percent": 100, "targets": targets})
        trackedits.save(self.ac, "travelling", {**now, **restored, "id": "restore"})
        trackcopy.save(self.ac, "travelling")
        check(target, 3)

    def test_parked_cars_share_one_native_model_and_keep_their_credits_beside_a_fountain(self):
        car, fountain = self.add("p1_zenvo_a"), self.add("fountain")
        self.keep([car, fountain])
        from app import trackmodels
        compact, _ = trackmodels.extend(self.ac, self.name, kn5.scan(self.kn5), {}, [car], for_save=True)
        budget = trackmodels.save_size(self.ac, self.name, [car], compact)
        view = trackview.index(self.ac, self.name)
        self.assertEqual(["mesh", "mesh"], [m["collision"] for m in view["models"]])
        self.assertEqual("car", view["objects"][car["id"]]["kinds"][0])
        trackcopy.save(self.ac, self.name, "car_and_fountain", "Car and fountain")
        target = Path(self.ac, "content/tracks/car_and_fountain")
        saved = kn5.scan(target / "car_and_fountain.kn5")
        self.assertTrue(any(m["name"].startswith("1WALL_m2l_model_") for m in saved["meshes"]))
        for instance in (car, fountain):
            package = target / "data/map2lap_models/assets" / instance["asset"]
            credit = "ProbablyNotG" if instance == car else "zabooz"
            self.assertIn(credit, (package / "LICENSE.txt").read_text(encoding="utf-8"))
            self.assertTrue((package / "original/model.glb").is_file())
        bank_file = target / "extension/map2lap_cars/models.kn5"
        self.assertGreater(budget, bank_file.stat().st_size)
        bank = kn5.scan(bank_file)
        self.assertEqual(3364, sum(m["indices"] // 3 for m in bank["meshes"]))

    def test_replacing_a_generator_treefx_tree_removes_its_old_line_and_keeps_height_and_turn(self):
        tree = {"model": "spruce", "pos": [12, 0, 15], "angle": 30, "size": 1, "width": 1}
        objectlist.write(self.kn5, self.objects, {"next": 1, "trees": {"0": tree}})
        folder = Path(self.root, "extension/trees")
        folder.mkdir(parents=True)
        treefx.write_models(folder, ["spruce"])
        treefx.write_text(folder, {"next": 1, "trees": {"0": tree}})
        library = next(a for a in builtinobjects.catalogue(self.ac) if a["builtin"]["name"] == "birch")
        now = trackedits.load(self.ac, self.name)
        result = trackedits.model(self.ac, self.name, {"base": now["base"], "revision": now["revision"], "model": library["id"],
            "replace": "trees#0", "keep_height": True})
        self.keep([result["model"]], result["placed"])
        index = trackview.index(self.ac, self.name)
        self.assertIn("trees#0", index["model_replacements"])
        matrix = np.asarray(index["model_matrices"][result["model"]["id"]]).reshape(4, 4).T
        np.testing.assert_allclose(matrix[:3, 3], tree["pos"])
        self.assertAlmostEqual(30, np.degrees(np.arctan2(matrix[0, 2], matrix[0, 0])))
        target_height = library["geometry"]["bounds"][1][1] - library["geometry"]["bounds"][0][1]
        self.assertAlmostEqual(treefx.size("spruce")[0] / target_height, np.linalg.norm(matrix[:3, 1]))
        trackcopy.save(self.ac, self.name, "replaced", "Replaced")
        lines = Path(self.ac, "content/tracks/replaced/extension/trees/trees.txt").read_text()
        rows = [t for line in lines.splitlines() if (t := treefx.parse(line))]
        self.assertEqual(1, len(rows))
        self.assertNotEqual("spruce", rows[0]["model"])
