#!/usr/bin/env python3
"""Fetch build-time source assets for LIFEVERSE (no login, CC0 only).

    python3 scripts/fetch_sources.py --manifest manifest.json
    python3 scripts/fetch_sources.py --manifest manifest.json \
        --textures concrete_wall_008,wood_planks --hdri kloofendal_48d_partly_cloudy_puresky
    python3 scripts/fetch_sources.py --manifest manifest.json --dry-run

What it downloads:
  * Poly Haven PBR texture sets + HDRIs (CC0) via https://api.polyhaven.com
    into sources/textures/<set_id>/ (diffuse/roughness/normal maps at the
    requested resolution, default 2k JPG). Which sets: manifest
    "texture_sets" (top level or per asset) plus --textures. If the manifest
    declares none, a small default set of generic surface textures is used.
  * Manifest assets that carry BOTH "direct_download_url" and a verified
    licence flag ("license_verified": true, or "license": {"verified": true})
    into sources/<source_file or id>.<ext>. Assets without a URL, or without
    the verified flag, are skipped with a note — the procedural builders in
    build_procedural_hd.py are the fallback, by design. This script never
    guesses download URLs for third-party models.

Behaviour: skips files that already exist with size > 0, retries transient
failures (3 attempts, exponential backoff), downloads to a .part file and
renames atomically, verifies size > 0 and Content-Length when the server
provides one. Exit code is non-zero only if a download that was attempted
ultimately failed; skips are not failures.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

POLYHAVEN_API = "https://api.polyhaven.com"
USER_AGENT = "LIFEVERSE-asset-pipeline/1.0 (build-time CC0 fetch)"
# Generic, long-lived Poly Haven texture ids used only when the manifest
# declares no texture sets. All CC0. If an id ever disappears the API lookup
# fails soft (note + continue) and materials fall back to procedural noise.
DEFAULT_TEXTURE_SETS = [
    "concrete_wall_008",
    "plastered_wall",
    "brick_wall_001",
    "wood_planks",
    "metal_plate",
    "fabric_pattern_07",
]
DEFAULT_HDRI = "kloofendal_48d_partly_cloudy_puresky"
# Map kinds we keep, in preference order per kind (Poly Haven file keys).
TEXTURE_MAP_KEYS = {
    "diffuse": ("Diffuse", "diffuse", "BaseColor", "basecolor", "Color"),
    "rough": ("Rough", "rough", "Roughness", "roughness"),
    "normal": ("nor_gl", "Normal", "normal", "nor_dx"),
}


def log(msg):
    print("[fetch] %s" % msg, flush=True)


def http_get_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url, dest, retries=3, dry_run=False):
    """Download url -> dest atomically. Returns True on success/skip."""
    if os.path.isfile(dest) and os.path.getsize(dest) > 0:
        log("skip (exists, %.1f KB): %s" % (os.path.getsize(dest) / 1024.0, dest))
        return True
    if dry_run:
        log("dry-run would download %s -> %s" % (url, dest))
        return True
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    part = dest + ".part"
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp:
                expected = resp.headers.get("Content-Length")
                expected = int(expected) if expected and expected.isdigit() else None
                written = 0
                with open(part, "wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        fh.write(chunk)
                        written += len(chunk)
            if written == 0:
                raise IOError("downloaded 0 bytes from %s" % url)
            if expected is not None and written != expected:
                raise IOError("size mismatch for %s: got %d, expected %d"
                              % (url, written, expected))
            os.replace(part, dest)
            log("downloaded %.1f KB -> %s" % (written / 1024.0, dest))
            return True
        except (urllib.error.URLError, IOError, OSError) as exc:
            last_error = exc
            try:
                if os.path.exists(part):
                    os.remove(part)
            except OSError:
                pass
            if attempt < retries:
                wait = 2 ** attempt
                log("attempt %d failed (%s); retrying in %ds" % (attempt, exc, wait))
                time.sleep(wait)
    log("FAILED %s -> %s (%s)" % (url, dest, last_error))
    return False


# --------------------------------------------------------------------------
# Poly Haven
# --------------------------------------------------------------------------
def _pick_file(files_node, resolution, formats):
    """Pick {url, size} from a Poly Haven files subtree.

    Shape: {<res>: {<fmt>: {"url": ..., "size": ...}}} but be tolerant of
    extra nesting. Prefers the requested resolution, then smaller ones.
    """
    if not isinstance(files_node, dict):
        return None
    res_order = [resolution, "2k", "1k", "4k", "8k", "512"]
    seen = []
    for res in res_order:
        if res in files_node and res not in seen:
            seen.append(res)
    seen += [k for k in files_node if k not in seen]
    for res in seen:
        node = files_node.get(res)
        if not isinstance(node, dict):
            continue
        for fmt in formats:
            entry = node.get(fmt)
            if isinstance(entry, dict) and entry.get("url"):
                return entry
        # Any format at this resolution beats a preferred format elsewhere.
        for entry in node.values():
            if isinstance(entry, dict) and entry.get("url"):
                return entry
    return None


def fetch_polyhaven_texture(set_id, textures_dir, resolution="2k", dry_run=False):
    """Download diffuse/rough/normal maps for one Poly Haven texture set."""
    try:
        files = http_get_json("%s/files/%s" % (POLYHAVEN_API, set_id))
    except Exception as exc:
        log("note: Poly Haven lookup failed for texture %r (%s); "
            "procedural material fallback will be used" % (set_id, exc))
        return True  # soft failure: fallback exists
    ok = True
    found_any = False
    for kind, keys in TEXTURE_MAP_KEYS.items():
        node = None
        for key in keys:
            if key in files:
                node = files[key]
                break
        if node is None:
            continue
        entry = _pick_file(node, resolution, ("jpg", "png", "exr"))
        if not entry:
            continue
        found_any = True
        ext = os.path.splitext(entry["url"].split("?")[0])[1] or ".jpg"
        # Filename carries the set id + map kind so build_procedural_hd's
        # texture lookup (name-fragment matching) finds it.
        dest = os.path.join(textures_dir, set_id, "%s_%s%s" % (set_id, kind, ext))
        ok = download(entry["url"], dest, dry_run=dry_run) and ok
    if not found_any:
        log("note: no downloadable maps found for Poly Haven texture %r; skipping"
            % set_id)
    return ok


def fetch_polyhaven_hdri(hdri_id, textures_dir, resolution="2k", dry_run=False):
    try:
        files = http_get_json("%s/files/%s" % (POLYHAVEN_API, hdri_id))
    except Exception as exc:
        log("note: Poly Haven lookup failed for HDRI %r (%s); skipping"
            % (hdri_id, exc))
        return True
    node = files.get("hdri") or files.get("HDRI") or files
    entry = _pick_file(node, resolution, ("hdr", "exr"))
    if not entry:
        log("note: no HDRI file found for %r; skipping" % hdri_id)
        return True
    ext = os.path.splitext(entry["url"].split("?")[0])[1] or ".hdr"
    dest = os.path.join(textures_dir, "hdri", "%s%s" % (hdri_id, ext))
    return download(entry["url"], dest, dry_run=dry_run)


# --------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------
def load_manifest(path):
    if not path or not os.path.isfile(path):
        return {}, []
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        assets = data.get("assets") if isinstance(data.get("assets"), list) else []
        return data, assets
    if isinstance(data, list):
        return {}, data
    return {}, []


def manifest_texture_sets(manifest, assets):
    """Collect Poly Haven set ids from manifest texture_sets declarations.

    Accepts: ["concrete_wall_008", ...] or
    [{"id"/"polyhaven_id"/"name": "..."} , ...], at top level or per asset.
    """
    found = []

    def absorb(value):
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for key in ("polyhaven_id", "id", "name", "set"):
                if value.get(key):
                    found.append(str(value[key]))
                    break
        elif isinstance(value, (list, tuple)):
            for item in value:
                absorb(item)

    absorb(manifest.get("texture_sets"))
    absorb(manifest.get("textures"))
    for asset in assets:
        if isinstance(asset, dict):
            absorb(asset.get("texture_sets"))
            absorb(asset.get("textures"))
    # De-duplicate, keep order.
    seen, unique = set(), []
    for item in found:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def licence_verified(asset):
    if asset.get("license_verified") is True or asset.get("licence_verified") is True:
        return True
    lic = asset.get("license") or asset.get("licence")
    if isinstance(lic, dict) and lic.get("verified") is True:
        return True
    return False


def fetch_manifest_assets(assets, sources_dir, dry_run=False):
    ok = True
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        aid = str(asset.get("id", "<no id>"))
        url = asset.get("direct_download_url") or asset.get("download_url")
        if not url:
            log("skip %s: no direct_download_url (procedural fallback)" % aid)
            continue
        if not licence_verified(asset):
            log("skip %s: direct_download_url present but licence not "
                "verified (set license_verified: true after checking); "
                "procedural fallback" % aid)
            continue
        source_file = asset.get("source_file")
        if not source_file:
            ext = os.path.splitext(str(url).split("?")[0])[1] or ".glb"
            source_file = aid + ext
        dest = os.path.join(sources_dir, os.path.basename(str(source_file)))
        ok = download(str(url), dest, dry_run=dry_run) and ok
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch LIFEVERSE source assets (CC0)")
    parser.add_argument("--manifest", default="manifest.json")
    parser.add_argument("--sources", default="sources",
                        help="sources directory (default: sources/ beside manifest)")
    parser.add_argument("--textures", default="",
                        help="comma-separated Poly Haven texture set ids")
    parser.add_argument("--hdri", default="",
                        help="comma-separated Poly Haven HDRI ids")
    parser.add_argument("--resolution", default="2k",
                        choices=("512", "1k", "2k", "4k", "8k"))
    parser.add_argument("--skip-textures", action="store_true")
    parser.add_argument("--skip-assets", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--category", default="",
                        help="only fetch manifest assets in this category")
    args = parser.parse_args(argv)

    manifest_path = os.path.abspath(args.manifest)
    base_dir = os.path.dirname(manifest_path)
    sources_dir = args.sources if os.path.isabs(args.sources) \
        else os.path.join(base_dir, args.sources)
    textures_dir = os.path.join(sources_dir, "textures")
    manifest, assets = load_manifest(manifest_path)
    if not os.path.isfile(manifest_path):
        log("note: manifest not found at %s; using defaults only" % manifest_path)

    ok = True
    if not args.skip_textures:
        sets = [s.strip() for s in args.textures.split(",") if s.strip()]
        sets += [s for s in manifest_texture_sets(manifest, assets) if s not in sets]
        if not sets:
            sets = list(DEFAULT_TEXTURE_SETS)
            log("no texture sets declared; using defaults: %s" % ", ".join(sets))
        for set_id in sets:
            ok = fetch_polyhaven_texture(set_id, textures_dir,
                                         resolution=args.resolution,
                                         dry_run=args.dry_run) and ok
        hdris = [s.strip() for s in args.hdri.split(",") if s.strip()]
        if not hdris:
            declared = manifest.get("hdri") or manifest.get("hdris")
            if isinstance(declared, str):
                hdris = [declared]
            elif isinstance(declared, list):
                hdris = [str(d.get("polyhaven_id") or d.get("id")) if isinstance(d, dict)
                         else str(d) for d in declared]
            else:
                hdris = [DEFAULT_HDRI]
        for hdri_id in hdris:
            if hdri_id and hdri_id != "None":
                ok = fetch_polyhaven_hdri(hdri_id, textures_dir,
                                          resolution=args.resolution,
                                          dry_run=args.dry_run) and ok
    if not args.skip_assets:
        if assets:
            sel = [a for a in assets if not args.category or str(a.get("category","")).lower()==args.category.lower()]
            ok = fetch_manifest_assets(sel, sources_dir, dry_run=args.dry_run) and ok
        else:
            log("no manifest assets to fetch")
    log("done (%s)" % ("all downloads OK" if ok else "some downloads FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
