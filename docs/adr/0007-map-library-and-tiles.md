# ADR 0007: Host map library, raster tiles, and CSP

- Status: Accepted
- Date: 2026-12-21

## Context

Phase 3c adds an interactive host map for setting origin/destination/stops,
blocking roads, previewing the server-computed route, and sending proposals.
Project rules require: no fake hazards, no crowdsourced/community features,
no third-party API key in web code or bundle, no server trust in a
client-computed route, distance/duration labelled as estimates, and
`© OpenStreetMap contributors, ODbL` attribution. The web app also has a
strict derived CSP and preserves `Referrer-Policy: no-referrer` on the
token-bearing `/join/*` URLs only.

## Decision

### Library

- Use **MapLibre GL JS `6.23.0`** (`maplibre-gl` pinned exact) behind one thin
  client-only wrapper, `components/map/waywise-map.tsx`. No API key or account
  token is needed, and MapLibre is BSD-3-Clause software.
- Load MapLibre through a dynamic import in a client component only. It is not
  server-rendered and is not part of any first-load JS chunk. The wrapper owns
  creation and cleanup (`map.remove()`, listeners, `ResizeObserver`) and
  accepts points/lines from the pure `lib/map/` logic, keeping the library
  swappable and testable with mocks.
- Custom map interaction state (tools, snap confirmation, preview requests,
  polyline6 decoding, GeoJSON conversion, bbox checks) lives in pure
  `lib/map/` modules with unit tests rather than inside MapLibre handlers.

### Raster tiles and attribution

- The raster tile template comes only from `NEXT_PUBLIC_TILE_URL` and must
  contain `{z}`, `{x}`, and `{y}`. No tile host is hardcoded in application
  source; the only default template lives in `apps/web/.env.example`
  (`https://tile.openstreetmap.org/{z}/{x}/{y}.png`).
- Production builds fail fast unless `NEXT_PUBLIC_TILE_URL` is an `https://`
  template. Plain `http://` is accepted only for loopback hosts in
  development.
- Attribution comes from `NEXT_PUBLIC_TILE_ATTRIBUTION` and defaults to
  `© OpenStreetMap contributors, ODbL`. It is always rendered in the map
  container and in the site footer.
- CSP is derived in `next.config.mjs` from the configured tile origin:
  - `img-src 'self' data: blob: <tileOrigin>`;
  - `connect-src 'self' <apiOrigin> <wsOrigin> <tileOrigin>`;
  - `worker-src 'self'` only. MapLibre's packaged production worker resolves
    to a same-origin `maplibre-gl-worker.<hash>.mjs` URL (`import.meta.url`),
    so `blob:` workers and `child-src` are not allowed; the production build
    and real Chromium e2e verify this with no CSP errors.
  - No broad `https:` source is allowed in either directive.
- `Referrer-Policy` remains `no-referrer` on `/join/*` only; every other route
  sends `strict-origin-when-cross-origin`, so normal map pages send an origin
  Referer to the configured tile host without exposing path/query data.

### OpenStreetMap tile policy

- The default `tile.openstreetmap.org` endpoint is for **light, interactive
  use only**: no bulk downloading, no offline/seeding/scraping, no prefetching
  tiles outside the view, and no hidden proxy. Tile requests from the browser
  go directly to the configured host with the page origin as Referer. The
  OpenStreetMap Foundation Tile Usage Policy requires valid attribution, a
  real Referer/user agent, and modest volume, and may block or throttle
  clients that violate it.
- **Before any public launch or meaningful traffic**, plan and switch to
  self-hosted tiles or a contracted tile provider, then set
  `NEXT_PUBLIC_TILE_URL` and `NEXT_PUBLIC_TILE_ATTRIBUTION` accordingly. Do
  not depend on the OSM tile servers for production scale or availability;
  there is no offline tile cache in this phase.
- Local tests never contact a real tile provider. Playwright starts
  `e2e/stub-tiles.mjs`, a local HTTPS server returning a 1×1 blank PNG with a
  throwaway self-signed certificate, sets `NEXT_PUBLIC_TILE_URL` to it, and
  asserts no `openstreetmap` request occurs and every tile response is 200.

### Scope

- The map is host-only in Phase 3c. Guests can review/accept/decline proposals
  and see closures as text/list entries, but there is no guest map or
  turn-by-turn navigation yet. Route geometry is drawn from server responses
  (preview, pending proposal, accepted proposal, closure polylines) and
  distance/duration are always labelled as estimates.

## Alternatives considered

- **Mapbox GL JS / Google Maps**: require an API key/account or usage
  billing, conflicting with the no-third-party-key-in-web rule; their tile
  terms also complicate self-hosting.
- **Leaflet**: smaller and simpler, but raster-only and without MapLibre's
  WebGL lifecycle/worker packaging; MapLibre offers a path to vector tiles and
  is key-free, so we accepted the dynamic chunk size.
- **Static server-rendered SVG/map image**: avoids a client map library but
  cannot support drag markers, tool clicks, and interactive closure editing
  without building a custom projection engine.
- **Self-hosted vector/raster tiles now**: better for scale but adds
  infrastructure outside Phase 3c; deferred with an explicit launch gate.

## Consequences

- MapLibre is ~1 MB minified in a dynamic client chunk plus a same-origin
  worker asset; it is absent from first-load chunks. Measured production
  first-load JS (uncompressed): `/` 477,803 → 477,901 bytes (+98), `/s/[id]`
  503,825 → 530,538 bytes (+26,713).
- The app requires WebGL to render the host map. Headless Chromium in this
  environment used ANGLE/SwiftShader software rendering; the UI reports map
  errors and the coordinate disclosure still works as a keyboard-accessible
  fallback path for setting points.
- The tile URL is configured at build time and production requires HTTPS.
  Changing providers means rebuilding with new `NEXT_PUBLIC_TILE_URL` (and
  attribution if required).
- Running a default OSM tile URL in production is allowed only for light use;
  public launch requires self-hosted/provider tiles, as recorded in
  `LIMITATIONS.md`.
- `NEXT_PUBLIC_TILE_URL` and `NEXT_PUBLIC_TILE_ATTRIBUTION` are build args in
  `apps/web/Dockerfile` and `docker-compose.yml`; `next start`/`next build`
  reject a missing or non-HTTPS production tile template.
