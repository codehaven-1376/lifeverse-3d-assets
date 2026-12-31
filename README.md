# LIFEVERSE — 3D Asset Pipeline

Automated pipeline that turns source models into game-ready, web-ready
**LOD0 / LOD1 / LOD2 `.glb`** assets for LIFEVERSE, publishes them as a
GitHub Release bundle, and deploys a browser viewer to GitHub Pages —
all from a single push. No local Blender install is needed to ship assets.

## Links

| What | URL |
|---|---|
| 🎮 Asset viewer (GitHub Pages) | https://<owner>.github.io/lifeverse-3d-assets/ |
| 📦 Release bundle (`lifeverse-assets.zip`) | https://github.com/<owner>/lifeverse-3d-assets/releases/tag/v1.0-assets |
| 🧾 Asset catalogue | [`manifest.json`](manifest.json) |

> Replace `<owner>` with the GitHub account/organisation that owns this
> repository. The viewer also accepts deep links, e.g.
> `…/lifeverse-3d-assets/?asset=08-white-sedan&lod=lod1&preset=golden`.

## How it works

```
manifest.json ──► scripts/fetch_sources.py ──► sources/downloads/
                                                        │
                        scripts/blender_process.py (Blender 4.2 LTS, headless)
                                                        │
                              dist/<id>/lod0.glb  lod1.glb  lod2.glb
                              dist/previews/<id>.png   dist/hdri/*.hdr
                                                        │
                        gltfpack -cc -kn  (meshopt compression, named nodes kept)
                                                        │
                        scripts/validate_glb.py  (fails the build on bad GLBs)
                                                        │
              ┌─────────────────────────────────────────┴───────────────────────┐
     GitHub Release v1.0-assets                              GitHub Pages site
     lifeverse-assets.zip                    index.html + manifest.json + dist/
```

1. **`manifest.json` is the single source of truth.** Every asset has an
   `id`, `name`, `category` (`buildings` / `vehicles` / `people` / `props`),
   a `status` and a `source` (see below), plus license/author credit fields.
2. **Fetch** — `scripts/fetch_sources.py --category <cat>` downloads the
   CC0/CC-BY source files for that category into `sources/downloads/`
   (build-time only; downloads are never committed).
3. **Process** — Blender runs headless
   (`blender --background --python scripts/blender_process.py -- --manifest
   manifest.json --category <cat> --out dist`), normalises scale/origin,
   builds the three LODs, renders a preview thumbnail and exports `.glb`.
   Assets whose status is `procedural_placeholder` are generated
   procedurally in Blender so the full catalogue always builds, even
   before a real model has been sourced.
4. **Compress** — [gltfpack](https://github.com/zeux/meshoptimizer)
   (`-cc -kn`) applies meshopt compression while keeping named nodes
   (doors, wheels, …) addressable. If gltfpack is unavailable the build
   still succeeds with uncompressed GLBs.
5. **Validate** — `scripts/validate_glb.py` checks every produced GLB
   (parseable, expected LOD files present, sane bounds/triangle counts).
   A validation failure fails the job, so a broken asset can never reach
   the Release or the viewer.
6. **Publish** — the four category jobs run in parallel as a matrix; a
   final job merges their `dist/` outputs, zips `lifeverse-assets.zip`,
   creates/updates the **`v1.0-assets`** GitHub Release, and deploys the
   viewer + `manifest.json` + `dist/` to GitHub Pages.

## Repository structure

```
lifeverse-3d-assets/
├── manifest.json                  # asset catalogue (source of truth)
├── viewer/
│   └── index.html                 # single-file Three.js viewer
├── scripts/
│   ├── fetch_sources.py           # download CC0/CC-BY sources at build time
│   ├── blender_process.py         # headless Blender: LODs, previews, GLB export
│   └── validate_glb.py            # GLB sanity checks (CI gate)
├── sources/
│   ├── README.md                  # how source fetching works
│   └── downloads/                 # fetched at build time, git-ignored
├── .github/workflows/
│   └── build-assets.yml           # CI: build matrix -> Release + Pages
└── dist/                          # build output, git-ignored (CI-generated)
    ├── <asset-id>/lod0.glb, lod1.glb, lod2.glb
    ├── previews/<asset-id>.png
    └── hdri/daylight.hdr, golden_hour.hdr, night.hdr
```

## CI details

- **Triggers:** pushes to `main` that touch `sources/**`, `scripts/**`,
  `manifest.json`, `viewer/**` or the workflow itself, plus manual
  `workflow_dispatch` (optionally a single category — a test build that
  deliberately does **not** republish the Release/Pages site).
- **Matrix:** one job per category (`buildings`, `vehicles`, `people`,
  `props`) on `ubuntu-latest`, so categories build in parallel and one
  bad category does not cancel the others (`fail-fast: false`).
- **Blender:** the official **4.2 LTS** Linux tarball (pinned version,
  cached with `actions/cache`). The apt `blender` package lags far behind
  and its Python API differs, so the tarball is the reliable route.
- **gltfpack:** pinned pre-built Ubuntu binary from the meshoptimizer
  GitHub releases; install/compression failures degrade gracefully to
  uncompressed GLBs instead of failing the build.
- **Permissions:** `contents: write` (Release), `pages: write` +
  `id-token: write` (Pages OIDC deploy).
- **Concurrency:** one run per ref; a newer push cancels the older run.

### One-time setup

1. **Settings → Pages → Build and deployment → Source: “GitHub Actions”.**
   The workflow also passes `enablement: true` to `actions/configure-pages`
   to try to switch this on automatically, but if the token may not
   administer Pages, set it manually once and re-run the workflow.
2. **Settings → Actions → General → Workflow permissions:** allow
   read/write so the Release and Pages deploy can publish.

## The viewer

`viewer/index.html` is a single self-contained file (Three.js 0.160 via
CDN import map; GLTF + DRACO + meshopt decoders, RGBE HDRI, OrbitControls).
Features:

- Asset selector + search, populated from `manifest.json`
  (with a built-in 30-asset fallback catalogue if the manifest is absent)
- LOD0 / LOD1 / LOD2 switcher
- **Daylight / Golden Hour / Night** lighting presets (sun colour/angle,
  sky, HDRI intensity; HDRI from `dist/hdri/`, Poly Haven CC0 fallback,
  room-environment fallback if both fail)
- Live stats: triangles, vertices, meshes, draw calls, bounding box in
  metres, file size, FPS
- Preview thumbnail strip (`dist/previews/<id>.png`)
- One-click `.glb` download of the currently shown LOD
- Auto-framing camera, ground grid + soft shadows, wireframe toggle,
  auto-rotate; mobile-usable and 16:9 friendly

It works in both layouts: deployed (viewer + `manifest.json` + `dist/` at
the site root) and in-repo (`viewer/` with `../manifest.json`,
`../dist/…`). Force one with `?base=./` or `?base=../`.

## Replacing a placeholder with a real model

Every catalogue entry starts life as a procedurally generated placeholder
so the pipeline is always green. To swap in a real model:

1. Obtain a **CC0 or CC-BY** model (see license policy below) as `.glb`,
   `.gltf`, `.blend`, `.fbx` or `.obj`.
2. Either:
   - **Commit it:** drop the file in `sources/` (e.g.
     `sources/vehicle_sedan.glb`) — small files only; or
   - **Fetch it at build time (preferred for large files):** host it at a
     stable direct-download URL and let `fetch_sources.py` pull it.
3. Edit the asset's entry in `manifest.json`:
   - set `"status"` from `"procedural_placeholder"` to `"ready"`
     (or the status value the scripts expect for real sources),
   - set `"source"` to the committed path (`sources/vehicle_sedan.glb`)
     or the download URL,
   - fill in `"license"` (`"CC0"` / `"CC-BY 4.0"`), `"author"` and
     `"source_url"` so credit is never lost.
4. Commit and push to `main`. CI rebuilds that category, regenerates the
   LODs/preview, republishes the Release bundle and redeploys the viewer.
   Check the result in the viewer (all three LODs, stats, thumbnail)
   before using the asset in-game.

## Running locally

Prerequisites: Python 3.11+, Blender 4.2 LTS on `PATH` (or pass its full
path), optionally [gltfpack](https://github.com/zeux/meshoptimizer/releases).

```bash
pip install numpy Pillow trimesh

# one category, exactly like CI:
python scripts/fetch_sources.py --category vehicles
blender --background --python scripts/blender_process.py -- \
    --manifest manifest.json --category vehicles --out dist
python scripts/validate_glb.py

# optional compression (per file):
gltfpack -i dist/vehicle_sedan/lod0.glb -o /tmp/lod0.glb -cc -kn \
  && mv /tmp/lod0.glb dist/vehicle_sedan/lod0.glb

# viewer (any static server; ES modules + fetch need http, not file://):
python -m http.server 8000
# then open http://localhost:8000/viewer/
```

## License policy

**CC0 and CC-BY assets only.** No CC-BY-SA, no “free for personal use”,
no ripped/commercial game assets, no exceptions — LIFEVERSE must stay
free to distribute commercially.

- Prefer **CC0** (Poly Haven, Kenney, Quaternius CC0 packs, ambientCG…):
  no attribution required, zero legal friction.
- **CC-BY** is acceptable only with the author + source recorded in
  `manifest.json` (`author`, `license`, `source_url`) so the credits
  screen / `NOTICE` can be generated from it. If credit cannot be
  verified, the asset does not enter the catalogue.
- HDRI environments are CC0 (Poly Haven).
- The pipeline code and viewer in this repository are project code;
  third-party models remain under their own licenses as recorded in
  `manifest.json`.
