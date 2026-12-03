"""One CSP model bank for every visible parked-car variant, shared by generated and edited placements."""
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np

from app import builtinobjects, modeldata, modelmesh, trackmodels
from scenery import parkedcars
from track import kn5, objectlist, obj_to_kn5

FOLDER = Path("extension/map2lap_cars")
CONFIG = "\n; Map2Lap parked cars\n[SCRIPT_...]\nSCRIPT = map2lap_parked_cars.lua\n"
SCRIPT = "map2lap_parked_cars.lua"
IDENTITY = tuple(np.eye(4).ravel())
BANK_VERSION = 1
# One data string avoids LuaJIT's per-function constant limit on city-sized tracks.
LOADER = """
local holders, models = {}, {}
local started = false
function script.update(dt)
  if started then return end
  started = true
  local root = ac.findNodes('luaRoot:yes')
  for row in placements:gmatch('[^\\n]+') do
    local v = {}
    for value in row:gmatch('%S+') do v[#v+1] = tonumber(value) end
    local i = #holders+1
    local holder = root:createNode('M2L_PARKED_' .. i, false)
    local m = holder:getTransformationRaw()
    m.side:set(v[2], v[3], v[4])
    m.up:set(v[5], v[6], v[7])
    m.look:set(v[8], v[9], v[10])
    m.position:set(v[11], v[12], v[13])
    holders[i] = holder
    models[i] = holder:loadKN5({filename='map2lap_cars/models.kn5', filter='nocol_m2lcar_' .. v[1] .. '_?'})
    if not models[i] then error('Could not load parked car ' .. v[1]) end
  end
  placements = nil
  ac.log('Map2Lap parked cars loaded: ' .. #models)
end
"""


def write_bank(folder, assets):
    """Write used snapshots in asset order, sharing content-named textures across all paint variants."""
    bank = folder / FOLDER
    bank.mkdir(parents=True, exist_ok=True)
    file, receipt = bank / "models.kn5", bank / "models.json"
    signature = [BANK_VERSION, modelmesh.ENCODER, assets]
    if file.exists() and receipt.exists():
        try:
            saved = json.loads(receipt.read_bytes())
        except (ValueError, UnicodeError):
            saved = {}
        if isinstance(saved, dict) and saved.get("inputs") == signature and saved.get("sha256") == trackmodels._file_hash(file):
            return
    root = kn5.Node(1, "parked_models", 1, matrix=IDENTITY)
    materials, images = [], {}
    for i, asset in enumerate(assets):
        source = folder / trackmodels.BUNDLE / "assets" / asset
        meta = trackmodels._verified(source, asset)
        model = modeldata.load((source / "original/model.glb").read_bytes())
        native, recipes = modelmesh.materials(model, asset, trackmodels.light("vehicle"))
        offset = len(materials)
        materials.extend(native)
        for name, recipe in recipes.items():
            if name not in images:
                images[name] = modelmesh.dds(model, recipe)
        for part in modelmesh.geometry(model, meta):
            for vertices, faces in modelmesh.pieces(part["vertices"], part["faces"]):
                pos = vertices["pos"]
                center = (pos.min(0) + pos.max(0)) / 2
                radius = float(np.linalg.norm(pos - center, axis=1).max())
                distance, shadows = obj_to_kn5.view("1WALL_cars")
                root.children.append(kn5.Node(2, f"nocol_m2lcar_{i}_{len(root.children)}", 1, visible=1,
                    cast_shadows=shadows, vertices=vertices, indices=faces.ravel(), bs_center=tuple(center),
                    bs_radius=radius, lod_out=distance + radius, material=offset + part["material"]))
    kn5.write(file.with_suffix(".tmp"), images.items(), materials, root)
    file.with_suffix(".tmp").replace(file)
    receipt.write_text(json.dumps({"inputs": signature, "sha256": trackmodels._file_hash(file)}), encoding="utf-8")


def export(target, scan, edits):
    """Write AC transforms from the Editor's exact model matrices, omitting deleted and density-hidden bindings."""
    target = Path(target)
    meta = scan.get("model_assets", {})
    hidden = {d["id"] for d in edits.get("deleted", [])}
    sorts = set(edits.get("object_sorts", []))
    visible = [m for m in scan.get("models", []) if meta[m["asset"]].get("native_car")
               and m["id"] + "#0" not in hidden and meta[m["asset"]]["name"] not in sorts]
    ext = target / "extension"
    script = ext / SCRIPT
    if not visible and not script.exists() and not (target / FOLDER).exists():
        return
    ext.mkdir(parents=True, exist_ok=True)
    config = ext / "ext_config.ini"
    original = config.read_bytes() if config.exists() else b""
    block = CONFIG.encode()
    kept = original.replace(block, b"").replace(block.replace(b"\n", b"\r\n"), b"")
    if visible:
        assets = sorted({m["asset"] for m in visible})
        write_bank(target, assets)
        indices = {asset: i for i, asset in enumerate(assets)}
        matrices = trackmodels.view_matrices({**scan, "models": visible}, edits.get("placed", []), edits.get("heights", []))
        rows = []
        for m in visible:
            values = np.reshape(matrices[m["id"]], (4, 4))[:, :3].ravel()
            rows.append(str(indices[m["asset"]]) + " " + " ".join(format(v, ".12g") for v in values))
        script.write_text("local placements = [[\n" + "\n".join(rows) + "\n]]\n" + LOADER, encoding="utf-8")
        kept += block
    else:
        script.unlink(missing_ok=True)
        for filename in ("models.kn5", "models.json"):
            (target / FOLDER / filename).unlink(missing_ok=True)
    if kept != original:
        config.write_bytes(kept)


def finish_build(kn5_path, parts):
    """Freeze generated parking rows as ordinary portable Editor bindings on the finished KN5."""
    track = Path(kn5_path)
    root = track.parent / trackmodels.BUNDLE
    manifest_path = root / "compiled.json"
    previous = json.loads(manifest_path.read_bytes()) if manifest_path.exists() else {}
    previous_assets = {m["asset"] for m in previous.get("models", [])} if previous.get("generated_parked") else set()
    assets, models = {}, []
    for part in parts:
        for i, spot in enumerate(objectlist.load_side(part).get("parked", [])):
            key = (spot["key"], spot.get("paint"))
            if key not in assets:
                meta, raw = builtinobjects.vehicle(*key)
                asset, record = trackmodels.snapshot_description(meta)
                package = root / "assets" / asset
                (package / "original").mkdir(parents=True, exist_ok=True)
                (package / "original/model.glb").write_bytes(raw)
                (package / "asset.json").write_bytes(trackmodels._json({**record, "id": asset}))
                shutil.copyfile(parkedcars.PACK / "LICENSE.txt", package / "LICENSE.txt")
                assets[key] = asset, meta
            identifier = hashlib.sha256(f"{Path(part).stem}#{i}".encode()).hexdigest()[:24]
            models.append({"id": "instance_" + identifier, "asset": assets[key][0], "at": spot["at"],
                           "basis": spot["basis"], "collision": "mesh", "replaces": None})
    if models:
        scan = kn5.scan(track)
        manifest = {"schema": trackmodels.SCHEMA, "generated_parked": True, "kn5": trackmodels._file_hash(track),
                    "models": models, "placed": [], "model_deleted": [], "model_heights": {},
                    "meshes": [m["name"] for m in scan["meshes"] if m["name"].startswith("1WALL_carcol_")]}
        trackmodels.write_compiled(root, manifest)
    elif previous.get("generated_parked"):
        manifest_path.unlink()
    for asset in previous_assets - {asset for asset, _ in assets.values()}:
        package = root / "assets" / asset
        if trackmodels.KEY.fullmatch(asset) and package.is_dir():
            shutil.rmtree(package)
    export(track.parent, {"models": models, "model_assets": dict(assets.values())}, {})
