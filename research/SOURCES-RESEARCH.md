# LIFEVERSE 3D asset sources — license + direct-download research

Date: 2026-12-31 (Asia/Karachi). Research only; no large files downloaded
(HEAD requests + 4-byte range check + response headers + Poly Haven API JSON only).
Scope: public GitHub repo, so **redistribution of the raw/converted files in the
repo** is the deciding test, plus commercial use. Rule applied: unclear license
or unverified direct URL = `procedural_placeholder`. All 30 slots below have a
license-clear candidate; quality/function caveats are listed per row and the
procedural fallback triggers are at the end.

**Standing quality warning:** Mint models are AI-generated single-mesh GLBs
(~19k triangles, 1 material, 3 textures). The user already rejected a Mint sedan
and ash tree as low-poly on 2026-12-30 (see `../../ASSET_LICENSES.md`). Every
Mint pick below needs preview-image approval before integration; do not present
them as photorealistic. Vinish models are code-made, textured, real-scale, with
named moving nodes / rigs where stated — generally the safer game-ready choice.

---

## 1. Source-by-source license findings

### 1.1 Vinish.dev — CC BY 4.0 (attribution required)

Checked: https://vinish.dev/free-3d-models/realistic-cars ,
https://vinish.dev/free-3d-models/skyscrapers , plus the category pages cited in
the table (colorful-town, low-poly-city, motorcycles, buses, business-people,
street-props, supermarket, apartment-buildings, broadleaf-trees, street-lamps,
garden, benches, cafe, furniture, pickups-and-suvs, police-and-firefighters,
doctors-and-nurses).

Exact license wording on every pack page (e.g. realistic-cars):

> "All models are made by vinish.dev and released under Creative Commons
> Attribution 4.0. You may use them in personal and commercial projects, change
> them and share them. The one condition is credit, for example in your game's
> credits, your app's about page or your video description:
> **"Executive Sedan" by vinish.dev (https://vinish.dev/free-3d-models/), CC BY 4.0**
> Each file carries its own credit line inside it (the glTF `asset.copyright`
> field), and each zip has a CREDITS.txt. If you change a model, say so after
> the credit, for example "recoloured"."

- Commercial use: **yes**. Redistribution (incl. in a public repo / sold game):
  **yes** ("change them and share them", CC BY 4.0). Attribution: **required**,
  wording above, one line per model + change note (recoloured/decimated/scaled).
- Branded/trademark: **no**. Cars: "original designs with no makes or logos…
  There are no real makes, model names, badges or logos, and the number plates
  are made up." Buildings/shops: "no names, signs or logos" / signs blank or
  picture-only. Police/doctor uniforms: blank badges, no insignia/crosses.
  Cafe pack has a made-up cafe name ("Little Ember") in menu textures — replace
  texture text if used close-up.
- Format: GLB (binary glTF 2.0, textures embedded) primary; glTF/OBJ/STL are
  generated in-browser from the GLB. **No FBX** (convert via Blender if needed).
  Real-world metres, +Y up, front +Z, ground y=0.
- Direct download pattern (verified 2026-12-31 by HEAD, `model/gltf-binary`):
  `https://models.vinish.dev/<category-slug>/<model-slug>.glb`
  e.g. `https://models.vinish.dev/realistic-cars/executive-sedan.glb`.
  A mirror host `https://vinish-models.pages.dev/<category>/<model>.glb` also
  returned 200 for the sedan. **CI can curl it with no login and no JS**:
  `curl -fL https://models.vinish.dev/realistic-cars/executive-sedan.glb`
  (curl's default User-Agent returned 200). Caveats: Python `urllib`'s default
  UA gets **403** — set any normal UA in scripts. HEAD returns no
  Content-Length; GET headers do. Range requests are ignored (200, full body).
  No hotlink/ToS restriction found on the pages; no login/signup/email.
- **Scene packs are the exception:** pieces from scene pages
  (public-place-scenes/city-hospital, supermarket-and-car-park,
  transport-scenes/city-intersection) and the street-props pack did **not**
  resolve under the pattern above (404 for every variant tried, incl.
  `street-props/bus-stop.glb`). Their license is the same CC BY 4.0, but the
  direct CI URL is **unverified** — do not build CI on them until the real file
  URL is captured from the page's download button. Table below avoids them.

### 1.2 Mint.gg — CC0 1.0 (no attribution)

Checked: https://mint.gg/free-3d-models/motorcycle-rickshaw plus collection and
model pages cited in the table.

Exact license wording (rickshaw page):

> "Free under CC0 1.0: no account, no attribution, commercial use allowed."
> "The Motorcycle Rickshaw 3D model is free for personal and commercial
> projects under CC0 1.0: download it without an account, change it and share
> it again, without crediting anyone. CC0 dedicates it to the public domain."
> FAQ: "…allows personal and commercial use, editing and redistribution with
> no attribution and no royalty, and the grant covers its 3 textures as well
> as the mesh. Mint generated the … model and applied CC0 to it, so the grant
> comes from the maker. A recognizable Motorcycle Rickshaw used as a logo may
> still raise trademark questions even though copyright is waived."

- Commercial use: **yes**. Redistribution: **yes**. Attribution: **not
  required** (optional courtesy credit only).
- Branded/trademark: models are AI-generated generics, but AI textures can
  contain gibberish text or logo-like marks. **Inspect every Mint texture
  before shipping** (bank, petrol pump, cashier, police-type models especially).
  CC0 waives copyright, not trademark.
- Format: GLB (binary glTF 2.0, static, textures embedded), **1 mesh /
  1 material / 3 textures** on every model checked. No rig, no skeleton, no
  animation, no separate wheel/door nodes — wheels cannot roll/steer and people
  cannot walk without re-rigging. FBX/OBJ/STL/USDZ are browser-side conversions
  on eligible pages (not direct CI URLs).
- Scale trap: delivered bounding boxes are normalised to ~1.9 m on the longest
  axis (rickshaw 0.863×1.61×1.9 m; bank 1.93×1.59×1.65 m; petrol pump
  1.9×1.1×1.62 m; abaya woman 0.713×1.91×0.41 m). Buildings need uniform
  scaling ×10–20 and texture resolution will stretch — check close-ups.
- Direct download pattern (verified by HEAD + 4-byte range `glTF` magic):
  `https://mint.gg/free-3d-models/download/<model-slug>.glb`
  e.g. `https://mint.gg/free-3d-models/download/motorcycle-rickshaw.glb`
  (2,982,120 bytes, 19,982 tris). **CI can curl it, no login/JS**, with a
  normal User-Agent (curl default UA and Mozilla UA both 200; Python urllib
  default UA 403; Referer alone does not help). Range requests work (206).
  Slugs are not always the display name (Bank Building =
  `neoclassical-bank-building`, though `bank-building` also resolved to the
  same byte size) — always HEAD-verify the exact slug, as done below.
  Note: opening the download link in a browser shows the model page and starts
  the download; curl gets the GLB directly. Low-poly variants (500–5,000 tris)
  exist for some models but are "free with a Mint account" — not used here.

### 1.3 Poly Haven — CC0 1.0 (no attribution), API-first

Checked: https://polyhaven.com/ , https://polyhaven.com/license , and the API
at `api.polyhaven.com` (522 models at check time).

Exact license wording (polyhaven.com/license):

> "Our assets are all licensed as CC0, which is effectively Public Domain…"
> "**You can use our assets for any purpose**, including commercial work.
> **You do not need to give credit** or attribution when using them (although
> it is appreciated). **You can redistribute them**, share them around, include
> them when sharing your own work, or even in a product you sell."

- Commercial use / redistribution: **yes / yes**. Attribution: not required.
- ToS limits are on the **website content, not the assets**: no scraping/data
  mining (use the API), and logos/renders/thumbnails/text are reserved — do
  not redistribute preview renders. API use is under separate API Terms:
  no key/signup, but **requests require a unique User-Agent header** (default
  Python UA returned 403; a named UA worked). If a live app displays Poly
  Haven content via the API, credit the source; downloaded/self-hosted CC0
  assets need no credit.
- Format: **glTF (not GLB)** — a small `.gltf` + `.bin` + texture files listed
  as `include` entries — plus FBX, USD, .blend. CI flow:
  `GET https://api.polyhaven.com/files/<slug>` (unique UA) → download the
  `gltf` entry at 1k + every `include` file from `dl.polyhaven.org`
  (direct file HEAD returned 200 with no special UA), then pack to GLB and
  downscale textures. File URL pattern:
  `https://dl.polyhaven.org/file/ph-assets/Models/gltf/1k/<slug>/<slug>_1k.gltf`
- Relevant models measured via API (`info/<slug>` polycount, `files/<slug>` 1k
  glTF total incl. textures):
  - `street_lamp_01` — 30,610 polys, 3.87 m tall, 1k glTF ≈ 2.17 MB total.
    (Already user-rejected once as low-poly; Vinish LED lamp is lighter.)
  - `street_lamp_02` — 20,338 polys, wall-mounted Victorian bracket, ≈1.87 MB.
    Wrong type for a road lamp.
  - `modular_street_seating` — 25,156 polys, 4.34 m bench kit, 1k ≈ 7.62 MB.
  - `painted_wooden_bench` — 630 polys, ≈1.99 MB (texture-heavy).
  - `planter_box_01` — 8,094 polys, ≈2.34 MB.
  - `metal_office_desk` — 6,898 polys, 2.0 m desk, ≈1.61 MB.
  - `outdoor_table_chair_set_01` — 9,828 polys, ≈1.24 MB. Good cafe-set alt.
  - `covered_car` — 12,592 polys, 4.38 m car under a cover, ≈2.35 MB.
    Parked-prop only; no wheels/interior, not a drivable sedan.
  - Trees are **unusable at mobile budget**: `jacaranda_tree` 312,356 polys /
    ≈214.6 MB at 1k, `island_tree_01` 3,729,692 / ≈66.3 MB,
    `tree_small_02` 4,652,585 / ≈101.0 MB. No traffic light, bus, fridge,
    shelf, cafe, or people models in the catalogue (keyword scan of all 522).

### 1.4 ambientCG — CC0 1.0 (textures/HDRIs, not needed for these 30)

License page (docs.ambientcg.com/license):

> "All ambientCG assets are provided under the Creative Commons CC0 1.0
> Universal License… You can copy, modify, distribute and perform the assets,
> even for commercial purposes, all without asking permission. You can include
> the raw files in your project, for example a video game."

Attribution not required; optional credit: "Created using <asset name> from
ambientCG.com, licensed under the Creative Commons CC0 1.0 Universal License."
Already used in LIFEVERSE for PBR textures. It does not solve any of the 30
model slots; keep for facade/road/floor materials on procedural fallbacks.

---

## 2. Candidate table — the 30 needed assets

Legend: **V** = Vinish CC BY 4.0 (credit line required, §1.1 wording with the
model name), **M** = Mint CC0 1.0, **PH** = Poly Haven CC0 1.0.
Sizes: Vinish = GET Content-Length header; Mint = HEAD Content-Length;
tris = pack range where the individual count is not published (Vinish) or exact
published count (Mint/PH). Every direct URL below returned **200
`model/gltf-binary`** on 2026-12-31 unless marked PH (API-verified).

| # | Needed | Verified source (model) | Lic. | Source page | Direct download URL (verified) | Size / tris | Caveats |
|---|---|---|---|---|---|---|---|
| 01 | glass-tower | V "Glass Office Tower", 184 m blue curtain-wall | CC BY 4.0 | vinish.dev/free-3d-models/skyscrapers | https://models.vinish.dev/skyscrapers/glass-office-tower.glb | 338,080 B; pack 532–16,240 tris, 68–988 KB | Shell, no interior; scale down for a city block (floor texture is 3.75 m/floor, so prefer cropping height in Blender over uniform shrink) |
| 02 | commercial-plaza | V "Shopping Mall", 2-storey, 48 m wide, plaza with planters/benches | CC BY 4.0 | vinish.dev/free-3d-models/colorful-town | https://models.vinish.dev/colorful-town/shopping-mall.glb | 2,673,216 B; pack 10,820–76,608 tris | Pastel "friendly town" style; recolour materials + add own Urdu/English plaza signage. Alt: skyscrapers/podium-tower (tower on shopping podium, also 200) |
| 03 | supermarket | V "Supermarket", single-storey + trolley shelter + car park | CC BY 4.0 | vinish.dev/free-3d-models/colorful-town | https://models.vinish.dev/colorful-town/supermarket.glb | 1,171,584 B; pack range as 02 | Exterior only; pair with 26–28 interior. Sign feature box is blank/picture — add own sign |
| 04 | bank | M "Bank Building" (neoclassical) | CC0 | mint.gg/free-3d-models/neoclassical-bank-building | https://mint.gg/free-3d-models/download/neoclassical-bank-building.glb | 2,255,636 B; 18,748 tris | Static single mesh, delivered 1.93 m wide → scale ×~12; neoclassical look, inspect AI texture for fake text/logos; preview approval needed |
| 05 | apartment-building | V "Balcony Apartment Building", 7 floors, glass-railed balconies | CC BY 4.0 | vinish.dev/free-3d-models/apartment-buildings | https://models.vinish.dev/apartment-buildings/balcony-apartment-building.glb | 1,107,588 B; pack 4,092–24,554 tris, 245 KB–1.1 MB | Exterior shell on a plot with trees/benches/lamps; no interior |
| 06 | hospital | M "Hospital Building" | CC0 | mint.gg/free-3d-models/collection/urban-buildings (model page slug `hospital-building`) | https://mint.gg/free-3d-models/download/hospital-building.glb | 2,323,812 B; 19,690 tris | Static, ~1.9 m delivered → scale up; inspect texture signage. Better-looking V "City Hospital" scene exists but its piece direct URL is unverified (404) — manual download only |
| 07 | petrol-pump | M "Petrol Pump Station" | CC0 | mint.gg/free-3d-models/petrol-pump-station | https://mint.gg/free-3d-models/download/petrol-pump-station.glb | 1,861,472 B; 19,614 tris | Static, delivered 1.9×1.1×1.62 m → scale ×~8; inspect pump/canopy texture for brand-like marks. Light alt: V low-poly-city/fuel-station (200) but flat low-poly style clash |
| 08 | white-sedan | V "Executive Sedan" recoloured white (Paint material) | CC BY 4.0 | vinish.dev/free-3d-models/realistic-cars | https://models.vinish.dev/realistic-cars/executive-sedan.glb | 3,810,216 B; pack 115,393–176,380 tris, 3.0–4.8 MB | Unbranded original design, full interior, Wheel_FL/FR/RL/RR + Steering_Wheel nodes. Hero weight — decimate for traffic. Credit must add "recoloured" |
| 09 | hatchback | V "Hot Hatchback", 4.22 m five-door | CC BY 4.0 | vinish.dev/free-3d-models/realistic-cars | https://models.vinish.dev/realistic-cars/hot-hatchback.glb | 3,999,948 B; pack range as 08 | Red as delivered; recolour via paint material; same decimation note |
| 10 | suv | V "Luxury SUV", pearl white, 4.96 m | CC BY 4.0 | vinish.dev/free-3d-models/realistic-cars | https://models.vinish.dev/realistic-cars/luxury-suv.glb | 4,459,420 B; pack range as 08 | Already white; unbranded; wheel/steering nodes |
| 11 | rickshaw | M "Motorcycle Rickshaw", red, green canopy, rear bench | CC0 | mint.gg/free-3d-models/motorcycle-rickshaw | https://mint.gg/free-3d-models/download/motorcycle-rickshaw.glb | 2,982,120 B; 19,982 tris | Static single mesh — wheels cannot roll/steer; delivered 0.863×1.61×1.9 m, scale to ~2.6 m long. South-Asian style fits; preview approval needed |
| 12 | motorcycle-125 | M "Red Commuter Motorcycle" | CC0 | mint.gg/free-3d-models/red-commuter-motorcycle | https://mint.gg/free-3d-models/download/red-commuter-motorcycle.glb | 2,672,504 B; 19,562 tris | Commuter shape closest to a 125, but static single mesh (no fork/wheel nodes). If drivable steering is required, use V motorcycles/street-motorcycle (200, Fork/Wheel/Swingarm nodes, pack 57,365–101,837 tris, 2.2–4.0 MB) and accept a bigger naked-bike look, or procedural |
| 13 | pickup | V "Crew Cab Pickup", 5.72 m, open bed | CC BY 4.0 | vinish.dev/free-3d-models/pickups-and-suvs | https://models.vinish.dev/pickups-and-suvs/crew-cab-pickup.glb | 4,724,232 B; pack 143,732–164,423 tris, 3.9–4.6 MB | Unbranded, full interior; decimate for traffic |
| 14 | bus | V "City Bus", 12 m low-floor, opening doors | CC BY 4.0 | vinish.dev/free-3d-models/buses | https://models.vinish.dev/buses/city-bus.glb | 5,378,544 B; pack 88,025–175,396 tris, 3.5–6.4 MB | Door/wheel/steering nodes, interior; repaint livery material to local colours |
| 15 | man-shalwar-kameez | M "Pakistani Man in Shalwar Kameez" | CC0 | mint.gg/free-3d-models/collection/modern-everyday-people/realistic | https://mint.gg/free-3d-models/download/pakistani-man-in-shalwar-kameez.glb | 1,851,248 B; 19,292 tris | Exact clothing, but **static, no rig** — standing NPC only unless re-rigged. No Vinish equivalent found |
| 16 | woman-abaya | M "Arab Woman in Abaya" | CC0 | mint.gg/free-3d-models/arab-woman-in-abaya | https://mint.gg/free-3d-models/download/arab-woman-in-abaya.glb | 1,234,704 B; 19,650 tris | Static, no rig; delivered height 1.91 m → scale to ~1.65 m |
| 17 | office-man | V "Businessman with Briefcase", 1.81 m navy suit | CC BY 4.0 | vinish.dev/free-3d-models/business-people | https://models.vinish.dev/business-people/businessman-with-briefcase.glb | 858,548 B; pack 13,940–15,656 tris, 786–995 KB | **Rigged 17-bone, Idle/Walk/Run** — best NPC option. Alt same pack: man-walking-with-phone (200) |
| 18 | cashier | M "Cashier Character" | CC0 | mint.gg/free-3d-models/collection/avatars-and-human-figures | https://mint.gg/free-3d-models/download/cashier-character.glb | 1,226,888 B; 19,712 tris | Static, no rig — fine behind checkout counter (28); inspect uniform texture for logos. No Vinish cashier found |
| 19 | police-officer | V "Patrol Officer", 1.8 m, blank badge | CC BY 4.0 | vinish.dev/free-3d-models/police-and-firefighters | https://models.vinish.dev/police-and-firefighters/patrol-officer.glb | 1,297,832 B; individual tris not captured | Rigged Idle/Walk/Run; generic uniform (light-blue shirt, navy tie/cap) — recolour toward local police colours, keep badge blank |
| 20 | doctor | V "Doctor in White Coat", 1.8 m, stethoscope + clipboard | CC BY 4.0 | vinish.dev/free-3d-models/doctors-and-nurses | https://models.vinish.dev/doctors-and-nurses/doctor-in-white-coat.glb | 900,968 B; individual tris not captured | Rigged 17-bone Idle/Walk/Run; no crosses/logos/text on coat |
| 21 | tree | V "Plane Tree", ~16 m street tree | CC BY 4.0 | vinish.dev/free-3d-models/broadleaf-trees | https://models.vinish.dev/broadleaf-trees/plane-tree.glb | 810,092 B; pack 7,016–17,304 tris, 428–992 KB | Alpha-card leaf sprays; scale to 7–9 m for street use. PH trees rejected (312k–4.65M polys, 66–215 MB at 1k) |
| 22 | street-lamp | V "Modern LED Street Light", 8 m pole, emissive head | CC BY 4.0 | vinish.dev/free-3d-models/street-lamps | https://models.vinish.dev/street-lamps/modern-led-street-light.glb | 213,328 B; pack 2,552–9,352 tris, 57–367 KB | Arm reaches +Z; emissive LED panel for night bloom. PH street_lamp_01 (CC0, 30,610 polys) is heavier and was user-rejected before |
| 23 | traffic-light | M "Three Lamp Traffic Light" | CC0 | mint.gg/free-3d-models/collection/city-and-street-props | https://mint.gg/free-3d-models/download/three-lamp-traffic-light.glb | 1,582,472 B; 19,624 tris | Static single texture — **lamps cannot switch state**; overlay own emissive discs or use procedural signal head if functioning lights are required. V low-poly-city/traffic-light (200, pack 112–4,618 tris) is the light fallback; V mast-arm scene piece URL unverified |
| 24 | bus-stop | M "Bus Stop Shelter" | CC0 | mint.gg/guides/best-free-street-prop-3d-models | https://mint.gg/free-3d-models/download/bus-stop-shelter.glb | 1,947,916 B; 18,890 tris | Static; scale-check shelter height. V street-props "Bus Stop" (3.2 m glass shelter) is CC BY but its direct file URL 404'd under every pattern tried — manual download only until URL captured |
| 25 | bench-planter | V "Park Bench" + V "Planter Box" (composite slot) | CC BY 4.0 | vinish.dev/free-3d-models/garden | https://models.vinish.dev/garden/park-bench.glb + https://models.vinish.dev/garden/planter-box.glb | 411,028 B + 459,292 B; individual tris not captured | 1.8 m cast-iron/hardwood bench; timber planter with boxwood. PH alt: painted_wooden_bench (630 polys) + planter_box_01 (8,094), both CC0 but glTF multi-file ≈4.3 MB at 1k |
| 26 | mart-shelf | V "Grocery Shelf", 1.33 m wide × 2.2 m, stocked | CC BY 4.0 | vinish.dev/free-3d-models/supermarket | https://models.vinish.dev/supermarket/grocery-shelf.glb | 841,076 B; pack 468–53,534 tris, 46 KB–1.4 MB, most 2k–25k | Goods are a separate node (can empty/restock); labels are made-up generics (RICE/PASTA/TEA), no brands |
| 27 | fridge-wall | V "Drinks Fridge" ×N tiled in a row | CC BY 4.0 | vinish.dev/free-3d-models/supermarket | https://models.vinish.dev/supermarket/drinks-fridge.glb | 1,181,868 B; pack range as 26 | 2 m two-door glass fridge, emissive "COLD DRINKS" sign, Doors/Drinks nodes; tile 4–6 for a wall. V scene "Supermarket Fridge Wall" piece exists but direct URL unverified (404) |
| 28 | checkout-counter | V "Checkout Counter", 2.4 m with belt/scanner/till | CC BY 4.0 | vinish.dev/free-3d-models/supermarket | https://models.vinish.dev/supermarket/checkout-counter.glb | 177,816 B; pack range as 26 | Emissive till/customer displays; pair with cashier (18) |
| 29 | cafe-set | V "Bistro Table Set", marble table + 2 bentwood chairs | CC BY 4.0 | vinish.dev/free-3d-models/cafe | https://models.vinish.dev/cafe/bistro-table-set.glb | 1,020,352 B; pack 700–71,690 tris, 182 KB–1.9 MB | Chair_1/Chair_2 separate nodes. Cafe pack menu textures carry made-up "Little Ember" text — swap if close-up. PH alt: outdoor_table_chair_set_01 (CC0, 9,828 polys, ≈1.24 MB 1k glTF) |
| 30 | office-desk | V "Office Desk", 1.4 m white desk, drawer pedestal | CC BY 4.0 | vinish.dev/free-3d-models/furniture | https://models.vinish.dev/furniture/office-desk.glb | 119,220 B; individual tris not captured | Drawers slide. PH alt: metal_office_desk (CC0, 6,898 polys, 2.0 m, ≈1.61 MB 1k glTF) if a heavier photoreal desk is wanted |

Count: **30/30 slots have a license-clear, direct-URL-verified candidate**
(21 Vinish CC BY 4.0 files incl. the 25 composite, 9 Mint CC0 files, 0 Poly
Haven primaries — PH kept as documented alternates). **0 slots are
procedural_placeholder on license grounds.**

---

## 3. CI download recipes (verified behaviour)

```bash
# Vinish (CC BY 4.0) — no login, no JS; curl default UA OK, urllib default UA 403
curl -fL -o executive-sedan.glb \
  https://models.vinish.dev/realistic-cars/executive-sedan.glb

# Mint (CC0) — no login, no JS; normal UA required, range supported
curl -fL -A "Mozilla/5.0" -o motorcycle-rickshaw.glb \
  https://mint.gg/free-3d-models/download/motorcycle-rickshaw.glb

# Poly Haven (CC0) — API needs a unique UA; then fetch .gltf + all include files
curl -s -A "LIFEVERSE-asset-fetch/1.0" \
  https://api.polyhaven.com/files/metal_office_desk
# -> gltf.1k entry url + include{} urls on dl.polyhaven.org (plain GET OK)
```

Pin every fetched file by SHA-256 in the manifest after first download: none of
these URLs is content-addressed, and Mint/Vinish can replace files in place.
Record per model: source page, direct URL, license, attribution line (Vinish),
byte size, SHA-256, and changes made (recolour/decimate/scale) — CC BY requires
the change note next to the credit.

Attribution block needed in repo/game credits (one line per Vinish model used):

```
"Glass Office Tower" by vinish.dev (https://vinish.dev/free-3d-models/), CC BY 4.0
… (repeat per model; append ", recoloured" / ", decimated" etc. where changed)
```

Mint and Poly Haven models need no credit; recording them anyway (as in
`ASSET_LICENSES.md`) is recommended for provenance.

## 4. Procedural-fallback triggers (not license failures)

Use `procedural_placeholder` instead of the table pick if any of these bite:

1. **Preview rejection** — Mint picks (04, 06, 07, 11, 12, 15, 16, 18, 23, 24)
   are AI single-mesh models; per standing rule, show preview images and get
   approval before integrating. The user has rejected Mint quality before.
2. **Animation/rig needed** — Mint people (15, 16, 18) and vehicles (11, 12)
   are static. Walking NPCs / steering wheels need re-rigging, a Vinish rigged
   substitute (17/19/20 pattern), or procedural.
3. **Functioning traffic light** — 23 cannot change lamp state; procedural
   signal head or emissive overlay required.
4. **Texture inspection fails** — any Mint texture showing real-looking logos
   or readable brand text must be repainted or the model dropped (CC0 does
   not clear trademark).
5. **Mobile budget** — Vinish hero vehicles (08–10, 13, 14) are 88k–176k tris
   each; decimate + texture-downscale before shipping, or use them as
   parked/hero only. Total raw download of the 30 picks ≈ 38 MB before
   processing.
6. **Unverified scene-pack URLs** — Vinish hospital/fridge-wall/mast-arm/
   bus-stop scene pieces are CC BY 4.0 but had no working direct URL; only
   adopt them after a manual download captures the real file URL + hash.

## 5. Method / evidence notes

- Pages read 2026-12-31 via browser search/open: the four user-supplied URLs
  (vinish realistic-cars, vinish skyscrapers, mint motorcycle-rickshaw,
  polyhaven.com) plus license pages and the category/collection pages cited.
- Direct URLs verified by HEAD (status, content-type, content-length where
  sent) and, for Mint, a 4-byte range GET confirming `glTF` magic. Vinish
  sizes from GET response headers without saving bodies. No model files were
  downloaded or written to the repo.
- Poly Haven numbers from `api.polyhaven.com/assets?t=models` (522 models),
  `info/<slug>` (polycount/dimensions/authors) and `files/<slug>` (1k glTF
  sizes incl. `include` textures).
- Not legal advice; license quotes are the sources' own wording, checked
  against CC BY 4.0 / CC0 1.0 as linked from those pages.
