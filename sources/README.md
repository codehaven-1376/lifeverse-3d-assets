# sources/

Raw input models for the LIFEVERSE asset pipeline. **Almost nothing in
this folder is committed to git** — sources are fetched fresh at build
time so the repository stays small and every build is reproducible from
`manifest.json` alone.

## How build-time fetching works

1. Each asset in [`../manifest.json`](../manifest.json) declares a
   `status` and a `source`.
2. In CI (and locally), before Blender runs:

   ```bash
   python scripts/fetch_sources.py --category <buildings|vehicles|people|props>
   ```

   downloads the source file for every asset in that category whose
   `source` is a URL, into `sources/downloads/` (git-ignored).
3. `scripts/blender_process.py` then reads the fetched file (or the
   committed path, or generates a procedural placeholder when the status
   is `procedural_placeholder`) and writes `dist/<id>/lod0|1|2.glb`
   plus `dist/previews/<id>.png`.

Because downloads happen per build, a source URL must be a **stable,
direct-download link** (no login walls, no expiring signed URLs, no
HTML interstitial pages). If a host cannot provide that, commit the file
instead (small files only) or re-host it somewhere stable.

## What may live here

| Path | Committed? | Notes |
|---|---|---|
| `sources/.gitkeep` | ✅ yes | keeps the folder in git |
| `sources/README.md` | ✅ yes | this file |
| `sources/<asset-id>.glb` (etc.) | ✅ allowed | hand-committed real model, small files only; point the manifest `source` at it |
| `sources/downloads/` | ❌ never | build-time fetch output, git-ignored |
| `sources/*.zip`, `*.tar*`, `*.7z`, `*.rar` | ❌ never | archives are fetched/extracted at build time |

## License rule

**CC0 / CC-BY only** (see the license policy in the root `README.md`).
Before adding a source — committed or fetched — record `license`,
`author` and `source_url` for that asset in `manifest.json`. An asset
without verifiable license/credit does not enter the pipeline.
