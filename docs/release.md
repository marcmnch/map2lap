# Releases and Linux

## Making a release

Prepare runtime artifacts in this order, from the repository root on Windows. Check for active Build/Worker processes
first and stop the generator server before replacing earthfast: it locks the `.pyd`. Toolchains and platform details:
[rust.md](rust.md); browser prerequisites and checks: [ui/AGENTS.md](../ui/AGENTS.md).

```powershell
# Native runtime files for both release platforms
.venv\Scripts\python.exe tools\build_native.py --linux        # earthfast.pyd + earthfast.abi3.so
.venv\Scripts\python.exe tools\build_modelconvert.py --linux  # Windows + Linux converter and notices
.venv\Scripts\python.exe tools\build_snow_worker.py           # Windows exe, also used inside Proton
.venv\Scripts\python.exe tools\build_acplugin.py              # Windows x64 AC plugin, also used inside Proton

# Compile WASM BEFORE building the UI: ui/build.ts copies this artifact into src/web
.venv\Scripts\python.exe tools\build_editor_geometry.py      # ui/assets/editorgeometry.wasm
.venv\Scripts\python.exe tools\check.py                      # unit tests + short KN5 build
Push-Location ui
bun install --frozen-lockfile
bun run check
bun run build                  # rebuilds src/web from the newly compiled WASM
bun --bun x playwright test e2e/editor.e2e.ts --project=chrome  # example targeted browser check
Pop-Location
```

Stop on any failed command. Check the generated files and commit them with their sources before packing the intended
release revision. Changing native or UI inputs afterwards requires rebuilding the affected artifacts and repeating the
relevant checks. **Editor WASM → UI build → release packaging** is mandatory: packaging does not compile them.
Choose browser test files or `-g` cases covering the changes in the release. Run those checks against the rebuilt bundle.

Each archive includes its platform's earthfast module and model converter/notices; the Linux converter is executable.
The tracked `engine/buildings/styles.json` is packed with the engine modules; changing it needs no Python code edit, but
does change the build's revisit cache key.
Both archives include `src/web`, `src/bin/snow-worker.exe` and `src/bin/map2lap.dll`. Packaging checks the
SHA-256 receipts for the snow helper and the AC plugin before creating either archive. For the plugin, put
`clang`, `lld-link` and `llvm-dlltool` on PATH (shipped build used LLVM 23.1.5). The builder targets Windows x64,
sets the PE timestamp to zero and checks for private paths. Commit `native/acplugin/`, the builder, the DLL and
`src/bin/map2lap.json` together. The plugin test always checks the receipt and compares a fresh build byte-for-byte
when Clang is available. End users need no LLVM, Rust, Bun or Blender. [Native race plugin](ac-plugins.md)
Product Play starts the snow helper with installed/enabled CSP and Map2Lap weather effects switched on; it exits with
the AC session, with Lua fallback if unavailable. Linux runs the shipped Windows helper inside AC's Proton runtime
so both processes see the same shared memory. [Snow helper lifecycle](rust.md#csp-snow-helper)

User-imported assets live in `library/` beside the app on both systems. It is excluded even from accidentally tracked release
inputs and is created by the app when needed. The Editor's shipped library is `assets/library/`: not in Git (too large), packed
into both archives by `make_release.py`, which stops when it is missing, and replaced by every update like the rest of `assets/`.
Never ship the user's root `library/`: the start scripts replace the folders an update contains.
The updater therefore also refuses ZIP or TAR.GZ archives with a `Map2Lap/library` entry before marking them ready to install.
Failed downloads or archive checks remove their staging files. Editor saves and app updates refuse to start while the other
is running, so the update restart cannot interrupt a Save.

Map2Lap's own generated library objects are enabled by the tracked `assets/builtin-objects.json` manifest and the shipped
scenery builders. Their content-addressed packages are prepared into `cache/builtin-objects` on first use and carry the
Map2Lap and BeamNG.Earth MIT notices. Both archives also ship the parked car models and their CC BY 4.0 credits in
`assets/parked-cars`. The Library prepares vehicle packages from those models. Native library trees retain their TreeFX
`.bin` in saved model bundles. Saved tracks keep their applied models independently of the generated cache.

Both start scripts stop on an installation copy error and keep `update/ready` and the downloaded files for retry on the
next start. Windows retries each failed robocopy operation five times, two seconds apart; codes 8 and above fail the update.
Errors stay visible, and the app starts only after every folder, top-level file and the starter itself has been copied.
The starter of the installed version applies an update: these checks protect only updates started by a version that already
contains them. An older starter, including 0.5.7, still has its original retry and error handling during its first update.

`.venv\Scripts\python.exe tools\make_release.py [--win | --linux]` builds, on Windows, both `dist\Map2Lap-<version>-win64.zip`
(python.org's embeddable Python) and `dist\Map2Lap-<version>-linux-x64.tar.gz` (python-build-standalone with the packages'
manylinux wheels), each with all packages, BeamNG.Earth and the textures. `tools/` and the tests stay out.

Before publishing, run `.venv\Scripts\python.exe tools\test_update.py --linux` to test the Windows and Linux packages.
Use `--from v<version>` to select a published starting version. The tool installs the new archives in temporary copies
using the installed version's starter commands. It checks the bundled Python, app version, native module import and
settings preservation. Linux runs on WSL's own filesystem. To check the entire update path, also verify download staging
and start the updated generator from an isolated installation on each platform.

A GitHub release `v<version>` carries both as its assets under exactly these names: the page's update check and "Install
update" look for the one of their system (`--target` of `gh release create` takes the full commit hash).
Release notes belong in that GitHub release; keep drafts/previews under ignored `out/`, not tracked documentation.

## Linux

Platform handling is in `app/system.py`: Steam and its libraries, AC's Proton prefix (its
`Documents` with `race.ini`), Play, processes, the folder picker, free memory.

The page detects the AC folder and enabled CSP locally and warns when either is missing or CSP differs from the
tested public 0.2.11. Play requires a detected AC installation. A CSP warning still allows launch, but newly built
tracks require enabled CSP to load. **Install CSP** downloads the official public archive,
checks and stages it, merges with rollback, and activates `dwrite.dll` last (`app/csp.py`). CSP is not bundled;
Build, Play and updates are refused during installation.

Weather and wind session controls are described in [editor-weather.md](editor-weather.md).

Play starts `acs.exe` the way Steam does (`_v2-entry-point` of the Steam Linux Runtime the Proton names, then `proton
waitforexitandrun`, with the `STEAM_COMPAT_*` environment), with the Proton Steam last used for AC
(`compatdata/244210/config_info`). It starts Steam first and waits until it is signed in (on Linux its
`logs/connection_log.txt`). `start.sh` and `Map2Lap.desktop` are `Start Map2Lap.bat`'s counterpart.
When CSP is installed and enabled, direct Proton Play adds `dwrite=n,b` to the launched process's `WINEDLLOVERRIDES`
unless an existing explicit override already names dwrite. It preserves other DLL overrides and changes no Steam settings
or persistent Wine registry entries. Steam-launched sessions need their own loader setting; Settings shows the launch
option. File installation and loader selection do not guarantee compatibility with every CSP/Proton version.

To develop on Linux: `python3.14 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, `./start.sh` (it takes
`.venv` when there is no bundled Python).
