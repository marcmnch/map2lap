# Tools

Before writing a probe, look here first: a question below has its tool in `tools/`, and each tool's `--help` has its commands. A new tool gets its
line here (`engine/tests/test_tools.py`).

| The question | The tool |
|---|---|
| Preview visual rain/snow, native fog and wind on Heiligenblut in public CSP, with reversible launch and live reload | `weather_preview/run.py [--mode auto\|rain\|snow\|off]`, `weather_preview/update.py [--check]`; see `weather_preview/README.md` |
| Try Rust snow geometry in an owned running AC preview, with automatic Lua fallback | `weather_preview/snow_rust.py [--stop]`; switch with `weather_preview/run.py --mode snowrust\|snowlua` |
| Build/start the Rust rain-bead simulation for front and side glass in the owned AC preview | `weather_preview/rain_rust.py [--stop]`; `weather_preview/run.py --mode rainrust\|rainlua` selects the backend |
| Pass/fail checks: unit tests and a short kn5 build | `check.py [--fast | <test file>]` |
| Compare legacy parked cars, baked pack geometry and CSP-shared pack models at identical stalls | `parked_car_gallery.py [--copies 3] [--ac-root <AC folder>]` (three synthetic tracks, staged under `out/` by default). Recreate the 42 credited model variants with `prepare_parked_cars.py <directory-with-three-source-GLBs>`. |
| Compare roof forms, materials, building parts, equipment and residential/commercial/industrial classes in House without map downloads | `building_gallery.py [--ac-root <AC folder>]` (synthetic labelled Editor/AC gallery; default stages under `out/`) |
| Compare generated trees/bushes, regional palettes and all terrain/road surfaces (including pavements, verges and ballast) in Vegetation | `vegetation_gallery.py [--ac-root <AC folder>]` (labelled production TreeFX models and surface samples; default stages under `out/`) |
| Compare TreeFX default and dimmed crown shading and isolate individual lighting inputs | `rendering_gallery.py [--ac-root <AC folder>]` (labelled variants, grey cards and production ground swatches; default stages under `out/`) |
| Repeat an AC lighting comparison on Windows or Proton with fixed cameras, renderer screenshots and recoverable settings | `rendering_preview.py start\|capture\|stop\|restore\|status`; [workflow](rendering_preview.md), camera bridge `rendering_camera.lua`, optional DXBC reader `rendering_disassemble.c` |
| Measure an unattended offline race on the installed AI line, archive telemetry and restore settings | `ai_race.py start <track> [--opponents 18 --laps 3 --car bmw_m3_e30_dtm --strength 95 --aggression 50]`, or e.g. `--opponents 3 --strengths 95,90,85` for individual strengths. Add `--rollover-ai 5` to turn opponent 5 onto its roof once after green. `--caution 0.5,1,2,4` sets CSP AI caution per opponent (one value sets all). `--side`, `--pass`, `--per-car`, `--target`, `--apex` install `map2lap.dll` and change the AI's spacing (stock 3.0, 2.5, 0.2, 1.5, 200 m; see `native/acplugin/spacing.h`); without them the race is stock, also after a Play race (Play uses 2.2, –, 0.05, 1.3, 80). `--dll-probe` installs `map2lap.dll` and logs AI hook bytes and per-car `AIDriver` values to `logs/map2lap_probe.txt`, archived with the run. `status`, `stop`, `restore`, `report` (`out/ai-race/<session>/report.json`) |
| A mark or a recorded drive from AC: what did the car feel, on what, where, on which side of the line? | `mark.py [track]`, then `docs/ac-reports.md` |
| All the data about a spot at once: map picture, roads and tags, heights, plans, decks, walls, surface, vegetation | `spot.py <track> --route <m>` |
| What grows at a spot and why it looks so: climate zone, land cover, ground painted, the map's areas, trees and bushes by sprite, the tile's cap | `plants.py <track> --route <m>` |
| The part of a long track that holds a bug, built into AC to drive it, a test track's not to be taken for | `debug_stretch.py <track> <from m> <to m>` |
| How much area under each exported tunnel vault lacks wheel support? | `measure.py <track> --roof-holes` (`roof_holes.py` samples the retained OBJ triangles) |
| Drives like grass: which physics (1ROAD, 1GRASS) lies under the line? | `measure.py <track> --surface --from <m> --to <m>` |
| Why is the ground at a spot road or grass: the map's roads there, each painting step | `ground_paint.py <track> <AC x> <AC z>` |
| Why does the ground lie at that height: elevation, grading, water, each plan's share, the decks | `heights.py <track> --from <m> --to <m> [--plans] [--decks]` |
| Why does this one ground point lie at that height: each plan's height there, who gives way, the point without each plan | `heights.py <track> --at <AC x>,<AC z>` |
| How did a road's heights come about: elevation, its pins, each step of the planner | `heights.py <track> --from <m> --to <m> --road <name or id> --steps` |
| What does the spot look like: carriageways, names, drawn asphalt, the plans' widths (look first) | `map_spot.py <track> --route <m>`, then Read the PNG |
| Which surface is that bump: deck, junction pad or ground? At the lanes you ask for? | `measure.py <track> --profile --from <m> --to <m> [--across -8,-4,0,4,8]` |
| Which bridge and tunnel ends would the Auto-Stitch build option stitch on an installed track, and why is one skipped? | `auto_stitch.py <track> <its retained build folder> <report.json>` |
| Which bridge part is here: does it tilt or lie level and why, what meets at its ends, is a pad paved there and why? | `heights.py <track> --from <m> --to <m> --decks` |
| A spot's G, steps, ground over a deck, against the reference | `measure.py <track> [--from <m> --to <m>]` |
| Rebuild and compare short and long test tracks, including the Circuit and Perth Area | `measure.py --all --long --build`. Use `--install` to drive them in AC. Add `--reference` only to replace the stored comparison values. |
| Holes in the ground, in the whole built area | `measure.py <track> --holes`, `check_drive.py` |
| Why does a wall between two roads stand there or not: each test per segment; does ground stand in front of its cut line? | `heights.py <track> --from <m> --to <m> --walls`, `measure.py <track> --walls` |
| A road beside the route: its profile, the ground across it, what it lies on | `heights.py <track> --from <m> --to <m> --road <name or id>` |
| Does the land away from the roads lie where the elevation and the map say: hillsides gone, water on land, water walls, a map area that is no water? | `surroundings.py <track>`, then Read the PNG |
| A tunnel portal's heights | `portal.py <track> <AC x> <AC z>` |
| Does a retained build have tunnel-portal holes, exposed or proud tubes, blocked mouths, bad internal joins, upper-road conflicts or dropped markings? | `measure_tunnels.py <track> [--json <file>]` (reads `out/tracks/<track>`; reports AC and map coordinates) |
| Rebuild the route or area recorded in a Track Debug session | `from_debug.py <session folder>`. [Inputs used for reproduction](../docs/ac-reports.md#finding-the-cause) |
| A stretch built again fast, with its profile | `stretch.py` |
| Did a change leave the tracks as they were, and if not, what moved and where (AC x, z, route metre)? | `compare_parts.py` (all a build leaves up to the OBJ), `compare_kn5.py` (kn5) |
| Why is a build slow: which step, what are the workers doing? | `watch_build.py`, then start the build |
| Why did this build differ from another: which worker built a tile after which, each cell's plan, each fault? | `build_trace.py <track> [--tile x,y]` |
| Which build switches do the test tracks get, so a build compares with the same code key? | `testbuild.py` (used by `measure.py` and `compare_parts.py`) |
| Does the same code build the same, round after round (minutes a round: before a merge or a release)? | `stability.py` |
| Which code does a build really run (before deleting code)? | `coverage.py` |
| What did a build make: shapes per tile, a kn5's materials | `inspect_tiles.py`, `read_kn5.py` |
| What does a track take of the Editor's memory limit: meshes by kind, textures, how far each limit reaches | `editor_memory.py <track>` |
| Can ground render regions retain every material at soft junctions and with filtering, and what textures/draws do they need? | `ground_regions.py [--size 2048] [--materials 12] [--gpu] [--hardware]` (CPU and WebGL prototypes; actual backend reported, no AC/FPS verdict) |
| A native crash (an access violation without a stack) | `crash.py` |
| Build the Rust module, read a DLL's imports | `build_native.py`, `pe_imports.py` |
| Build the Editor's portable Rust geometry kernel for browser workers | `build_editor_geometry.py` |
| Build the shipped CSP snow helper for Windows and Linux/Proton | `build_snow_worker.py` |
| Build the shipped native AC timing DLL and its hash receipt | `build_acplugin.py` |
| Install or remove the native AC timing DLL with the game closed | `ac_plugin.py install\|remove [--ac <AC folder>]` |
| Make a release, test its update | `make_release.py`, `test_update.py` |
| The CC0 textures a clone lacks | `get_textures.py` |
| The Editor's shipped library (`assets/library`, packed by `make_release.py`): every shown CC0 object of `library/` simplified, textures as they are | `build_library.py [--level 25]` |
| Painted ground materials for `library/`: every look the build draws (land covers, roads, verge, streams, rock faces) and snow/rock/scree/grass mixtures, in the build's colours, with normal and roughness maps | `painted_ground.py --out <folder> [--import] [--only <names>]` |
| Build the bundled FBX/OBJ import converter for Windows and Linux | `build_modelconvert.py` |
