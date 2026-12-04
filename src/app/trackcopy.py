"""Save in the Editor: a track as its draft (trackedits) says, written from its source (tracksource), in its place or as a copy: its
whole folder, its kn5 without those objects' triangles, collision and the backs of walls too, with its objects placed anew (trackplace)
and its height changes (trackheights), its TreeFX trees as the draft leaves them in its object list and trees.txt (tracktrees). No build:
the geometry of everything else is the same to the byte. Its map2lap.json holds the
recipe ("edits": source, ids, sorts, height changes, placements, the kn5 written), so the Editor shows the source and whatever was changed
can come back. No build from the map replaces such a track (generator, server); a copy built from its route has none of this.
"""
import contextlib
import os
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from app import (ailanejobs, lanerecording, cardensity, mytracks, placement, trackcopies, trackdetail, trackedits, trackheights, trackkerbs, trackpaint, trackstitch, trackplace, tracksource, tracksurfaces,
                 tracktrees, trackvariation, trackview, trackwalls, weather, treespacing)
from track import aihints, ailinestate, dnfparking, editorinfo, fastlane, groundmaterial, kn5, objectlist, route_race

TEMPORARY, OLD = ".map2lap_new_", ".map2lap_old_"     # (folders AC doesn't show: a new track until it is whole, an old one until replaced)
ROOM_FACTOR = 1.1               # the disk must hold the kn5 once more, and a little: the rest of a track's folder is small
OLD_KEYS = ("edited_from", "mod_of", "mod_of_title")    # (what the Rebuild of before wrote: a "modded" track)
_making = threading.Lock()      # (one at a time: the name and the disk's room are decided before the work)


class Busy(Exception):
    """A new track is being made already."""


class Refused(Exception):
    """This track can't be made now, for the reason it says."""


def _belonging(objects):
    """{id of an object: ids that go with it}: what belongs to it, and a pole's wires in any tile. Pure."""
    out = {}
    for tile, entry in objects.items():
        for k, parent in enumerate(entry["parents"]):
            if parent >= 0:
                out.setdefault(f"{tile}#{parent}", []).append(f"{tile}#{k}")
        for number, ids in entry.get("with", {}).items():
            out.setdefault(f"{tile}#{number}", []).extend(ids)
    return out


def faces_left_out(scan, objects, deleted, object_sorts=()):
    """({mesh number: bool per triangle, True what goes}, the ids that go). deleted: ids; a listed object takes along what goes with
    it, an id of no listed object (a TreeFX tree's: tracktrees) has no triangles. object_sorts: of listed objects, each of them as
    if deleted alone: what goes is what any of them takes along. Pure."""
    going = {}

    def mark(i, a, b):
        going.setdefault(i, np.zeros(scan["meshes"][i]["indices"] // 3, bool))[a:b] = True

    belonging, seen, queue = _belonging(objects), set(), list(deleted)
    if object_sorts:        # (those that are there: a saved track's own list keeps the numbers of what it left out, without triangles)
        wanted = set(object_sorts)
        queue += [f"{tile}#{k}" for tile, entry in objects.items()
                  for k, sort in enumerate(objectlist.sorts_of(entry)) if sort in wanted and entry["faces"][k]]
    while queue:
        id_ = queue.pop()
        if id_ in seen:
            continue
        seen.add(id_)
        base, number = id_.rsplit("#", 1)
        number = int(number)
        if base in objects:
            for i, a, n in objects[base]["faces"][number]:
                mark(i, a, a + n)
            queue += belonging.get(id_, ())
    return going, seen


def _copy_folder(source, target, skip):
    """The track's folder but the files in skip, relative to it."""
    def ignore(folder, names):
        here = os.path.relpath(folder, source)
        return [n for n in names if os.path.normpath(os.path.join(here, n)) in skip or n.startswith(".map2lap_objects_")]
    shutil.copytree(source, target, ignore=ignore)


def _ui_title(root, title):
    """The new title for Content Manager and AC's own list."""
    path = os.path.join(root, "ui", "ui_track.json")
    try:
        with open(path, encoding="utf-8") as f:
            ui = trackedits.json.load(f)
    except (OSError, ValueError):
        return
    ui["name"] = title
    with open(path, "w", encoding="utf-8") as f:
        trackedits.json.dump(ui, f, ensure_ascii=False, indent=2)


def busy():
    """Whether a track is being saved now: a build or a deletion waits for it."""
    return _making.locked()


@contextlib.contextmanager
def alone():
    """No Save while in it (a deletion, the sources cleaned): Busy if one runs."""
    if not _making.acquire(blocking=False):
        raise Busy("")
    try:
        yield
    finally:
        _making.release()


def tidy(ac):
    """On server start: what a Map2Lap ended in the middle of saving a track left behind. A half new one goes; a track moved aside to
    be replaced comes back, if nothing took its place; sources no track names go."""
    tracks = os.path.join(ac, "content", "tracks")
    for name in os.listdir(tracks) if os.path.isdir(tracks) else []:
        path = os.path.join(tracks, name)
        if name.startswith(TEMPORARY):
            shutil.rmtree(path, ignore_errors=True)
        elif name.startswith(OLD):
            target = os.path.join(tracks, name[len(OLD):])
            if os.path.exists(target):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.rename(path, target)
    with alone():
        tracksource.tidy(ac)


def save(ac, name, copy_to=None, title=None, revision=None, may_start=lambda: None):
    """The track name as the Editor shows it, its draft applied to its source: {"name", "title", "left_out"}. In its place, or (copy_to:
    a folder name not in use) as a new track beside it, which takes the draft along (the track's own goes back to its recipe). title:
    the requested display title (None: the current title, with _edit on in-place saves). revision: the draft's revision the page saved;
    another one on disk is refused, so what is written is what the page shows. may_start: raises Refused while a build runs (the
    server's), asked with this module's lock held. Refused: nothing to do, the draft or the kn5 changed, the disk is too full, or the
    file is in use. Busy: another one is being saved. Nothing is left behind when it fails."""
    if not _making.acquire(blocking=False):
        raise Busy(name)
    try:
        may_start()
        target = copy_to or name
        with ailanejobs.changing(Path(ac, "content", "tracks", target, target + ".kn5")):
            return _save(ac, name, copy_to, title, revision)
    finally:
        _making.release()


def _replace(temporary, target):
    """temporary in the place of target. A kn5 AC has open can't be moved: then target stays as it is."""
    old = os.path.join(os.path.dirname(target), OLD + os.path.basename(target))
    shutil.rmtree(old, ignore_errors=True)      # (left over from an earlier attempt)
    try:
        os.rename(target, old)
    except OSError as e:
        raise Refused("Could not replace it: close Assetto Corsa (or Content Manager's preview) and try again") from e
    try:
        os.rename(temporary, target)
    except BaseException:
        os.rename(old, target)
        raise
    shutil.rmtree(old, ignore_errors=True)


def _disk(folder):
    """Which disk the folder lies on."""
    return os.stat(folder).st_dev


def _check_room(tracks, size, source_too, extra=0):
    """Refused unless a kn5 of size bytes fits once more in the folder tracks, and (source_too: a source is to be copied) once more
    where the sources lie: two disks when AC was moved, one that holds both then."""
    needs, at = {}, {}
    for folder, room in ((tracks, (size + extra) * ROOM_FACTOR), (mytracks.ROOT, size if source_too else 0)):
        disk = _disk(folder)
        needs[disk], at[disk] = needs.get(disk, 0) + room, folder
    if any(shutil.disk_usage(at[disk]).free < room for disk, room in needs.items()):
        raise Refused(f"Not enough room on the disk: this needs {sum(needs.values()) / 1e9:.0f} GB free")


def _save(ac, name, copy_to, title, revision):
    try:
        edits = trackedits.load(ac, name, for_write=True)
    except trackedits.Conflict as error:
        raise Refused("The track changed since these edits were made") from error
    if revision is not None and edits["revision"] != revision:
        raise Refused("The changes on the disk are not the ones shown: read them again")
    own = trackview.kn5_path(ac, name)
    path, source = trackview.served(ac, name)
    if edits["base"] != objectlist.state_of(path):
        raise Refused("The track changed")
    changed = (edits["deleted"] or edits["object_sorts"] or edits["heights"] or edits["placed"] or edits["copies"] or edits["paints"]
               or edits.get("models") or edits.get("surfaces") or edits.get("trees") or edits.get("walls") or edits.get("kerbs") or edits.get("stitches") or edits.get("aiLine") or edits.get("aiCorrections") or edits.get("aiMargins")
               or edits.get('tree_spacing') or edits.get('car_density'))
    # (a cold track's kn5 holds its model bindings and regional paints itself: an empty list there removes them, so it is a change)
    built = trackview.recipe(ac, name) if source is None else None
    held = built and built.get("cold_models") and any(built[key] for key in ("models", "paints", "placed", "deleted"))
    if not (changed or held or source or copy_to or (built and (built.get("aiLine") or built.get("aiCorrections") or built.get("aiMargins")))):
        raise Refused("Nothing to save: nothing is changed")
    objects, trees = trackview.list_of(path), trackview.treefx_of(path)
    # (the first Save: the track as it is, kept before anything is written. Replaced, its file itself can stay as that; a copy leaves
    # the track in its place, which needs a source of its own)
    linked = tracksource.link(ac, name, own, objects, trees) if source is None and not copy_to else None
    try:
        return _written(ac, name, edits, own, source or linked, objects, trees, copy_to, title)
    except BaseException:
        if linked and linked not in tracksource.named(ac):
            tracksource.drop(linked)
        raise


def _written(ac, name, edits, own, source, objects, trees, copy_to, title):
    """The track written as edits say, from its source, its id (None: none yet, one is copied now), its object list objects and
    TreeFX section trees (None for none). What save returns."""
    manual_edits = edits
    log = []
    model_edits = treespacing.effective(edits)
    edits = cardensity.effective(model_edits)
    folder = os.path.dirname(own)
    path = tracksource.kn5_of(source) if source else own
    source_objects = objects
    source_scan = kn5.scan(path)
    from app import trackmodels
    inherited = trackmodels.compiled(ac, name, path)
    copied_scan, objects = trackcopies.build(path, source_scan, objects, edits["copies"])
    walls = edits.get("walls", [])
    scan, objects = trackwalls.extend(path, copied_scan, objects, walls,
                                     {w["material"]: trackwalls.asset(ac, name, w["material"]) for w in walls if w["material"]})
    scan = trackkerbs.extend(scan, edits.get("kerbs", []))
    scan = trackstitch.extend(path, scan, edits.get("stitches", []))
    scan, objects = trackmodels.extend(ac, name, {**scan, "model_source_path": path}, objects, edits.get("models", []), for_save=True)
    scan = {**scan, "model_images": trackmodels.images(ac, name, scan, own)}       # (the last Save holds them already)
    # (bundled before placements, heights and deletions: they all work on face ranges, as in the source's own shared meshes)
    scan, objects = trackmodels.bundle(scan, objects, edits["placed"])
    added = scan["meshes"][len(source_scan["meshes"]):]
    # The source needs no new textures; every appended node has 53 fixed bytes, its length-prefixed name, vertices and indices.
    extra = sum(53 + len(kn5._s(m["name"])) + m["vertices"] * kn5.VERTEX.itemsize + m["indices"] * 2 for m in added)
    extra += trackmodels.save_size(ac, name, edits.get("models", []), scan) if edits.get("models") else 0
    try:
        trackpaint.validate(ac, name, edits["base"], edits["paints"])
        descriptors = trackpaint.descriptors(ac, name, edits["base"], edits["paints"])
        from app import tracknative
        tracknative.prepare(ac, name, descriptors, source_scan, path)     # (painted tiles not kept from the last Save, at once)
        textures = {d["i"]: d for d in trackdetail.native_descriptors(ac, name, descriptors)}
        extra += (trackdetail.save_size(textures.values(), source_scan, path, tracknative._mask_folder(name))     # (its last Save's region copies)
                  + trackpaint.bundle_size(ac, name, edits["paints"]))
        extra += trackdetail.binding_size(ac, name, path, textures.values(), source_scan)
    except (ValueError, OSError) as error:
        raise Refused(str(error)) from error
    _check_room(os.path.dirname(folder), os.path.getsize(path), not (source or tracksource.exists(tracksource.id_of(name, own))), extra)
    try:                            # (before a source is made: refused, nothing is left behind)
        change = trackplace.changed(path, scan, objects, edits["heights"], edits["placed"])
        from track import groundnormals
        change = groundnormals.changed(path,change)
    except trackheights.InTheWay as e:
        raise Refused(str(e)) from e
    if source is None:
        source = tracksource.make(ac, name, own, source_objects, trees)
        path = tracksource.kn5_of(source)
    info, new = mytracks.load(folder), copy_to or name
    kind = mytracks._kind(info)
    if not title:
        title = info["title"]
        if not copy_to and not title.endswith("_edit"):
            title += "_edit"
    temporary, target = (os.path.join(os.path.dirname(folder), prefix + new) for prefix in (TEMPORARY, ""))
    if copy_to and os.path.exists(target):
        raise Refused(f"A track called {copy_to} is there already")
    shutil.rmtree(temporary, ignore_errors=True)        # (left by a Map2Lap that ended halfway)
    going, seen = faces_left_out(scan, objects, [d["id"] for d in edits["deleted"]], edits["object_sorts"])
    for i, first, count in scan.get("wall_hidden", []):
        going.setdefault(i, np.zeros(scan["meshes"][i]["indices"] // 3, bool))[first:first + count] = True
    for i, mask in tracksurfaces.going(scan, edits.get("surfaces", [])).items():
        going[i] = going.get(i, np.zeros_like(mask)) | mask
    from app import tracknative
    for i, mesh in enumerate(scan["meshes"]):
        if mesh["name"].startswith(tracknative.PREFIX):
            going[i] = np.ones(mesh["indices"] // 3, bool)
    consumed = {m["id"]: m.get("replaces") for m in inherited["models"]} if inherited else {}
    for i, mesh in enumerate(source_scan["meshes"]):
        if inherited and mesh["name"] in inherited["meshes"]:
            going[i] = np.ones(mesh["indices"] // 3, bool)
    replacements = [m["replaces"] for m in edits.get("models", [])
                    if m.get("replaces") and consumed.get(m["id"]) != m["replaces"]]
    if replacements:
        hidden, _seen = faces_left_out(source_scan, source_objects, replacements)
        for i, mask in hidden.items():
            if source_scan["meshes"][i]["name"].startswith("nocol_"):
                going[i] = going.get(i, np.zeros_like(mask)) | mask
    try:
        skip = {name + ".kn5", name + '.uv2', objectlist.FILE, str(trackpaint.BUNDLE)}
        skip.update((str(fastlane.FILE), str(ailinestate.FILE)))
        if kind != "area":
            skip.add(str(aihints.FILE))
        _copy_folder(folder, temporary, skip)
        new_kn5 = os.path.join(temporary, new + ".kn5")
        materials, images, change, added, native_config, drop_textures, native_files = trackdetail.saved(ac, name, edits["base"], textures.values(), scan, change, path, added)
        if scan.get("wall_images"):
            materials = materials if materials is not None else scan["materials"]
            images.extend(scan["wall_images"].items())
        if scan.get("kerb_images"):
            materials = materials if materials is not None else scan["materials"]
            images.extend(scan["kerb_images"].items())
        if edits.get("models"):
            materials = materials if materials is not None else scan["materials"]
            present = {t[0] for t in source_scan["textures"]}
            images.extend((n, raw) for n, raw in scan.get("model_images", {}).items() if n not in present)
            # (a model image of the saved kn5 no material uses any more, one an older encoder made, goes)
            used = {n for m in materials for _slot, _number, n in m.maps}
            drop_textures = {*drop_textures, *(n for n in present if n.startswith("map2lap_model_") and n not in used)}
        from app import modeltrees
        trackvariation.write(temporary, materials if materials is not None else scan["materials"], native_config + modeltrees.config(scan))
        if materials is None and not images:
            moved = kn5.without_faces(path, new_kn5, going, change, added, None, renderable=native_files.get('renderable',{}))
        else:
            names, replace = [t[0] for t in source_scan["textures"]], native_files.get("replace", {})
            moved = kn5.without_faces(path, new_kn5, going, change, added, lambda i: replace.get(names[i]) if i < len(names) else None,
                                      materials=materials, textures=images, drop_textures=drop_textures, renderable=native_files.get('renderable',{}))
        from app import trackuv2
        trackuv2.write(path, new_kn5, added)
        now_at = trackheights.list_moved(placement.list_placed(objects, edits["placed"]), edits["heights"])
        trees = tracktrees.saved(trees, edits)
        objectlist.write(new_kn5, objectlist.after_filter(now_at, moved, going, seen), trees)
        if trees:                   # (its models are in the folder copied: every one stays, so a tree taken back has its model)
            os.makedirs(os.path.join(temporary, "extension", "trees"), exist_ok=True)
            from scenery import treefx
            treefx.write_text(os.path.join(temporary, "extension", "trees"), trees)
        editorinfo.copy(path, new_kn5)
        trackpaint.export(ac, name, edits["paints"], temporary)
        trackwalls.export(ac, name, walls, temporary)
        trackmodels.export(ac, name, edits.get("models", []), temporary, new_kn5, model_edits, inherited)
        from app import parkedmodels
        parkedmodels.export(temporary, scan, edits)
        modeltrees.export(ac, name, scan, temporary, edits)
        trackdetail.write_bindings(ac, name, path, textures.values(), scan, new_kn5)
        tracknative.write_source(ac, name, path, textures.values(), scan, new_kn5, edits["paints"])
        weather.install_track(temporary)
        recipe = {"source": source, "base": edits["base"], "deleted": manual_edits["deleted"],
                  'tree_spacing': edits.get('tree_spacing'), 'car_density': edits.get('car_density'),
                  "object_sorts": edits["object_sorts"], "heights": edits["heights"], "placed": edits["placed"], "copies": edits["copies"], "paints": edits["paints"],
                  "models": edits.get("models", []), "surfaces": edits.get("surfaces", []), "trees": edits.get("trees", []), "walls": walls,
                  "kerbs": edits.get("kerbs", []),
                  "stitches": edits.get("stitches", []), "aiCorrections": edits.get("aiCorrections", []),
                  "aiLine": edits.get("aiLine"), "aiMargins": edits.get("aiMargins", []),
                  "trees_next": edits.get("trees_next", 0), "detail_profile": trackdetail.PROFILE,
                  "region_geometry": tracknative.GEOMETRY_CACHE_VERSION, "ground_format": groundmaterial.GROUND_FORMAT,
                  "kn5": objectlist.state_of(new_kn5), "saved": time.time()}
        if inherited:
            recipe["model_source"] = inherited
        mytracks.save(temporary, {**{k: v for k, v in info.items() if k not in OLD_KEYS}, "title": title, "edits": recipe})
        _ui_title(temporary, title)
        staged_old = os.path.join(temporary, name + ".kn5")
        dnfparking.remove(staged_old)
        route_race.update_copy(staged_old, new_kn5, source_scan["points"])
        lane_state = None
        if kind == "area":
            if not route_race.ac_running():
                aihints.install(Path(temporary), None)
        else:
            source_slot = ailanejobs.track(own)
            with source_slot.condition:
                if edits.get("aiLine") or (info.get("edits") or {}).get("aiLine"):
                    try:
                        lane_state = lanerecording.stage(Path(own), Path(new_kn5), edits.get("aiLine"))
                    except ValueError as error:
                        raise Refused(str(error)) from error
                else:
                    lane_state = ailinestate.carry(folder, new_kn5, kind == "circuit")
                hints = ailinestate.hints_state(Path(temporary), kind == "circuit")
                lane_state["hints"] = {key: hints[key] for key in ("state", "unplaced")}
            dnfparking.install(Path(new_kn5))
        # (a build started or a tab saved meanwhile: the triangles counted are no more the ones to go)
        if objectlist.state_of(path) != edits["base"] or trackedits.load(ac, name)["revision"] != edits["revision"]:
            raise Refused("The track or its changes changed meanwhile: nothing was saved")
        try:                        # (their files, copied just now, are what the ground above was made from)
            trackpaint.validate(ac, name, edits["base"], edits["paints"])
        except (ValueError, OSError) as error:
            raise Refused(str(error)) from error
        if not copy_to and os.path.isfile(os.path.join(folder, route_race.RACE)) and route_race.ac_running():
            raise Refused("Close Assetto Corsa before replacing this Route's timing files")
        if copy_to:
            os.rename(temporary, target)
        else:
            _replace(temporary, target)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    if copy_to:                     # (the copy's list is its recipe, with this track's Undo steps; this track's goes back to its own, or none)
        for step in (lambda: trackedits.clear(copy_to), lambda: trackedits.hand_history(ac, name, copy_to, edits["base"], edits["revision"]),
                     lambda: trackedits.clear(name, edits["revision"])):
            try:
                step()
            except OSError:         # (the copy is whole, so it is saved: a draft left only shows as changes not saved)
                pass
    return {"name": new, "title": title, "aiLine": lane_state, "left_out": _counted(seen, objects), "log": log}


def _counted(seen, objects):
    """How many of the ids faces_left_out took had triangles to lose: a saved track's own list keeps what it left out before, empty.
    Pure."""
    def there(id_):
        base, number = id_.rsplit("#", 1)
        return base not in objects or bool(objects[base]["faces"][int(number)])
    return sum(map(there, seen))
