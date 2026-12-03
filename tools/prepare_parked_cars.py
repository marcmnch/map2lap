"""Prepare the three Ultimate Low-Poly Car Packs as independent ground-centred, +Z-forward GLBs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from app import modeldata, modelimport

PACKS = {
    "ultimate_low-poly_car_pack.glb": "6b102016b33667c0f6d4054d09385dd4fa3ff013b25456cf6e6c5f3cee4d744d",
    "ultimate_low-poly_car_pack_2.glb": "a3062ff5d5515ce353f029a98c6ce920d433ef74e47ab33b86e43e59937fd986",
    "ultimate_low-poly_car_pack_3.glb": "42b080ffee05a5cbdd539c5ffba4c72d9ff3d1aa4ebd35f0f69597bf34b6080d",
}


def descendants(nodes, number):
    """Node numbers below a vehicle root, including the root. Pure."""
    yield number
    for child in nodes[number].get("children", []):
        yield from descendants(nodes, child)


def vehicle(model, instances, name):
    """Bake the authored node transforms into one GLB, keeping materials, UV0 and flat normals. Pure."""
    parts, materials, slots = [], [], {}
    for instance in instances:
        transform = instance.transform[:3, :3]
        for number in instance.primitives:
            p = model.primitives[number]
            pos = p.positions @ transform.T + instance.transform[:3, 3]
            normals = p.normals @ np.linalg.inv(transform)
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
            if p.material not in slots:
                slots[p.material] = len(materials)
                materials.append(model.materials[p.material])
            faces = p.indices[:, ::-1] if np.linalg.det(transform) < 0 else p.indices
            parts.append((pos, normals, p.uvs, faces, slots[p.material]))
    points = np.concatenate([p[0] for p in parts])
    low, high = points.min(0), points.max(0)
    anchor = (low + high) / 2
    anchor[1] = low[1]
    # In all three source scenes the cars face -Z. A half turn keeps their handedness.
    turn = np.array([-1, 1, -1])
    extras = {**model.document["asset"]["extras"], "vehicle": name,
              "modifications": "Separated vehicles, baked node transforms, centred ground anchors and aligned noses to +Z."}
    doc = {"asset": {"version": "2.0", "generator": "Map2Lap", "extras": extras}, "scene": 0,
           "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}], "meshes": [{"primitives": []}],
           "accessors": [], "bufferViews": [], "materials": materials}
    binary = bytearray()

    def accessor(values, kind):
        data = np.ascontiguousarray(values, dtype="<u2" if kind == "SCALAR" else "<f4")
        binary.extend(bytes(-len(binary) % 4))
        index = len(doc["accessors"])
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": data.nbytes})
        desc = {"type": kind, "componentType": 5123 if kind == "SCALAR" else 5126, "bufferView": index, "count": len(data)}
        if kind == "VEC3":
            desc.update(min=data.min(0).tolist(), max=data.max(0).tolist())
        doc["accessors"].append(desc)
        binary.extend(data.tobytes())
        return index

    for pos, normals, uv, faces, slot in parts:
        attrs = {"POSITION": accessor((pos - anchor) * turn, "VEC3"), "NORMAL": accessor(normals * turn, "VEC3"),
                 "TEXCOORD_0": accessor(uv, "VEC2")}
        doc["meshes"][0]["primitives"].append({"attributes": attrs, "indices": accessor(faces.ravel(), "SCALAR"), "material": slot})
    return modelimport._with_images(doc, binary, [], [])


def prepare(sources, folder):
    """Write the selected vehicles, catalogue and credits from the three pinned source files."""
    catalogue, notices, surfaces = {}, [], {}
    folder.mkdir(parents=True, exist_ok=True)
    for pack, (file, digest) in enumerate(PACKS.items(), 1):
        raw = (sources / file).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"Unexpected revision of {file}")
        doc, binary = modeldata._chunks(raw)
        # Pack 3 includes extra UV channels. All three are untextured, with authored material colours.
        for mesh in doc["meshes"]:
            for primitive in mesh["primitives"]:
                for attribute in list(primitive["attributes"]):
                    if attribute.startswith("TEXCOORD_") and attribute != "TEXCOORD_0":
                        del primitive["attributes"][attribute]
        model = modeldata.load(modelimport._with_images(doc, binary, [], []))
        nodes = doc["nodes"]
        instances = {i.node: i for i in model.instances}
        root = next(n for n in nodes if n["name"] == "RootNode")
        credits = doc["asset"]["extras"]
        notices.extend([credits["title"], credits["author"], credits["source"], credits["license"], ""])
        for number in root["children"]:
            name = nodes[number]["name"]
            family, suffix = re.fullmatch(r"(.+?)(\.001)?", name).groups()
            colour = "B" if suffix else "A"
            key = f"p{pack}_{family.lower().replace(' ', '_')}_{colour.lower()}"
            if pack == 3 and family == "The Pacific":
                (folder / (key + ".glb")).unlink(missing_ok=True)
                continue
            catalogue[key] = f"Parked {family} ({pack}{colour})"
            group = [instances[n] for n in descendants(nodes, number) if n in instances]
            glb = vehicle(model, group, name)
            (folder / (key + ".glb")).write_bytes(glb)
            body, _ = modeldata._chunks(glb)
            counts = {}
            for part in body["meshes"][0]["primitives"]:
                material = body["materials"][part["material"]]["name"]
                counts[material] = counts.get(material, 0) + body["accessors"][part["indices"]]["count"]
            surfaces[key] = counts
    # Compare each authored paint pair. One side can share body red with a lamp. Use the
    # side with a separate body slot. The Icebreaker's second, smaller changed slot is trim.
    bodies = {}
    for first in sorted(key for key in catalogue if key.endswith("_a")):
        second = first[:-1] + "b"
        for key, other in ((first, second), (second, first)):
            changed = surfaces[key].keys() - surfaces[other].keys()
            if changed:
                bodies[key] = max(changed, key=surfaces[key].get)
                break
        else:
            raise ValueError(f"No separate body paint for {first}")
    (folder / "body-materials.json").write_text(json.dumps(bodies, indent=2) + "\n", encoding="utf-8")
    (folder / "catalogue.json").write_text(json.dumps(catalogue, indent=2) + "\n", encoding="utf-8")
    notices.append("Map2Lap separated the original vehicles and colour variants, baked their transforms, "
                   "centred their ground anchors and aligned their forward directions.")
    (folder / "LICENSE.txt").write_text("\n".join(notices) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, help="Directory containing the three original GLBs")
    parser.add_argument("--out", type=Path, default=ROOT / "assets/parked-cars")
    args = parser.parse_args()
    prepare(args.sources, args.out)
