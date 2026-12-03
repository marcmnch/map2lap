"""Build matched parking lots with legacy geometry, baked pack meshes and pooled CSP models."""
import argparse
from dataclasses import replace
import functools
import json
from pathlib import Path
import shutil
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "src")]
from app import modeldata, modelmesh, trackmodels
from scenery import cars
from track import kn5, obj_to_kn5

PACK = ROOT / "assets/parked-cars"
IDENTITY = tuple(np.eye(4).ravel())
QUAD = np.array([[0, 1, 2], [0, 2, 3]])
# References own loaded CSP resources and must stay alive for the life of this track script.
LOADER = """
local holders, models = {}, {}
local function placeCars()
  local root = ac.findNodes('luaRoot:yes')
  for i, spot in ipairs(spots) do
    local holder = root:createNode('M2L_PARKED_' .. i, false)
    holder:setPosition(vec3(spot[2], 0, spot[3]))
    holder:setOrientation(vec3(spot[4], 0, 0), vec3(0, 1, 0))
    holders[i] = holder
    models[i] = holder:loadKN5({filename = 'cars/models.kn5', filter = 'nocol_' .. spot[1] .. '_?'})
    if not models[i] then error('Could not load parked car ' .. spot[1]) end
  end
  ac.log('Map2Lap parked cars loaded: ' .. #models)
end
local started = false
function script.update(dt)
  if not started then
    started = true
    placeCars()
  end
end
"""


@functools.lru_cache(maxsize=48)
def visual(key):
    """Prepare a local model, its native materials, texture bytes and bounds once for both comparison tracks."""
    model = modeldata.load((PACK / (key + ".glb")).read_bytes())
    parts = modelmesh.geometry(model, {"anchor": [0, 0, 0], "metres_per_unit": 1})
    materials, recipes = modelmesh.materials(model, key, trackmodels.light("vehicle"))
    textures = {name: modelmesh.dds(model, recipe) for name, recipe in recipes.items()}
    nodes = []
    for part in parts:
        for vertices, faces in modelmesh.pieces(part["vertices"], part["faces"]):
            pos = vertices["pos"]
            center = (pos.max(0) + pos.min(0)) / 2
            radius = float(np.linalg.norm(pos - center, axis=1).max())
            distance, shadows = obj_to_kn5.view("1WALL_cars")
            nodes.append(kn5.Node(2, f"nocol_{key}_{len(nodes)}", 1, vertices=vertices, indices=faces.ravel(),
                                  cast_shadows=shadows, visible=1, material=part["material"], lod_out=distance + radius,
                                  bs_center=tuple(center), bs_radius=radius))
    return nodes, materials, textures, np.array(model.bounds)


def move(points, x, z, direction):
    """Local +Z-forward values in a stall facing east or west. Pure."""
    return points[:, [2, 1, 0]] * [direction, 1, -direction] + [x, 0, z]


def hull(bounds, x, z, direction, i):
    """A closed, two-sided collision proxy for the flat comparison stalls. Pure."""
    low, high = bounds
    corners = np.array([[xx, yy, zz] for yy in (low[1], high[1]) for xx, zz in
                        ((low[0], low[2]), (low[0], high[2]), (high[0], high[2]), (high[0], low[2]))])
    points = move(corners, x, z, direction)
    faces = np.array([[a, b, c] for face in [(0, 1, 2, 3), (4, 7, 6, 5),
                      *((j, j + 4, (j + 1) % 4 + 4, (j + 1) % 4) for j in range(4))]
                      for a, b, c in ((face[0], face[1], face[2]), (face[0], face[2], face[3]))])
    verts = np.zeros(8, kn5.VERTEX)
    verts["pos"] = points
    center = points.mean(0)
    return kn5.Node(2, f"1WALL_carcol_{i}", 1, vertices=verts, indices=np.vstack((faces, faces[:, ::-1])).ravel(),
                    bs_center=tuple(center), bs_radius=float(np.linalg.norm(points - center, axis=1).max()),
                    visible=0, renderable=0)


def scenery(folder, places, mode, materials=None, textures=None):
    """Write used shared models or append baked artwork; both variants use identical physical proxies."""
    root = kn5.Node(1, "parked_cars", 1, matrix=IDENTITY)
    ext = folder / "extension"
    ext.mkdir(parents=True, exist_ok=True)
    offsets = {}
    bank = kn5.Node(1, "parked_models", 1, matrix=IDENTITY)
    if mode == "pooled":
        (ext / "cars").mkdir(exist_ok=True)
        materials, textures = [], {}
    for key in dict.fromkeys(row[0] for row in places):
        nodes, native, images, _bounds = visual(key)
        offsets[key] = len(materials)
        materials.extend(native)
        textures.update(images)
        if mode == "pooled":
            bank.children.extend(replace(node, material=node.material + offsets[key]) for node in nodes)
    if mode == "pooled":
        kn5.write(ext / "cars/models.kn5", textures.items(), materials, bank)
    for i, (key, x, z, direction) in enumerate(places):
        nodes, _, _, bounds = visual(key)
        root.children.append(hull(bounds, x, z, direction, i))
        if mode == "baked":
            for node in nodes:
                data = node.vertices.copy()
                data["pos"] = move(data["pos"], x, z, direction)
                for field in ("normal", "tangent"):
                    data[field] = move(data[field], 0, 0, direction)
                center = move(np.asarray([node.bs_center]), x, z, direction)[0]
                root.children.append(replace(node, name=node.name + "_" + str(i), vertices=data,
                                             material=offsets[key] + node.material, bs_center=tuple(center)))
    if mode == "pooled":
        rows = [f"  {{'{key}', {x}, {z}, {direction}}}," for key, x, z, direction in places]
        (ext / "parked_cars.lua").write_text("local spots = {\n" + "\n".join(rows) + "\n}\n" + LOADER, encoding="utf-8")
        with (ext / "ext_config.ini").open("a", encoding="utf-8") as stream:
            stream.write("\n[SCRIPT_...]\nSCRIPT = parked_cars.lua\n")
    shutil.copyfile(PACK / "LICENSE.txt", (ext / "cars" if mode == "pooled" else ext) / "LICENSE.txt")
    return root


def build(ac_root, places, mode):
    """Stage an independently driveable track for the given car placements and representation."""
    from building_gallery import write_materials
    from track import make_obj, make_track_folder
    name = "map2lap_parked_cars_" + mode
    title = "Parked cars / " + mode
    end = max(p[2] for p in places) + 10
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        path = work / "track.obj"
        obj = make_obj.Obj(str(path))
        pad = np.array([[-22., -end, 0], [22., -end, 0], [22., 25., 0], [-22., 25., 0]])
        obj.add("1ROAD_road_parking", "asphalt", pad, pad[:, :2], QUAD)
        if mode == "legacy":
            spots = [(x, -z, 0, 0 if direction == 1 else 180) for _, x, z, direction in places]
            obj.add("1WALL_cars_gallery", "cars", *cars.build(spots, fill=np.ones(len(spots))))
        obj.close()
        write_materials(work / "track.mtl", {"asphalt"})
        if mode == "legacy":
            cars.make_atlas(work / "textures/cars.png")
            with (work / "track.mtl").open("a") as stream:
                stream.write("newmtl cars\nKd 1 1 1\nmap_Kd textures/cars.png\n")
        anchor = work / "anchor.json"
        anchor.write_text(json.dumps({"route": [[0, 15], [0, -end + 4]]}))
        make_track_folder.AC = str(ac_root)
        folder = Path(make_track_folder.make(name, title, obj=str(path), preview="", parts=[str(path)],
                                             bounds=(-22, -25, 22, end)))
        track = folder / (name + ".kn5")
        obj_to_kn5.convert(str(path), str(track), str(anchor))
    if mode != "legacy":
        data = kn5.read(track)
        textures = {n: raw for n, _, raw in data["textures"]}
        children = scenery(folder, places, mode, data["materials"], textures)
        data["root"].children.extend(children.children)
        kn5.write(track, textures.items(), data["materials"], data["root"])
    return {"track": name, "cars": len(places), "kn5_bytes": track.stat().st_size,
            "folder_bytes": sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ac-root", type=Path, default=ROOT / "out/parked-cars/ac")
    parser.add_argument("--copies", type=int, default=3, help="Copies per original paint variant")
    args = parser.parse_args()
    if args.copies < 1:
        parser.error("--copies must be positive")
    keys = sorted(p.stem for p in PACK.glob("*.glb"))
    places = [(key, -6. if i % 2 else 6., 3. * (i // 2), 1 if i % 2 else -1)
              for i, key in enumerate(keys * args.copies)]
    ac_root = args.ac_root.resolve()
    report = [build(ac_root, places, mode) for mode in ("legacy", "baked", "pooled")]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
