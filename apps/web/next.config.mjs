const apiUrl = process.env.NEXT_PUBLIC_API_URL;
const tileUrl = process.env.NEXT_PUBLIC_TILE_URL;
const isDevelopment = process.env.NODE_ENV !== "production";

const REQUIRED_TILE_TOKENS = ["{z}", "{x}", "{y}"];
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/**
 * Validate the raster tile template and return its origin for CSP.
 * Production builds require https://; no tile host is hardcoded here.
 */
export function resolveTileOrigin(raw, production) {
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) {
    throw new Error(
      "NEXT_PUBLIC_TILE_URL must be set to an https:// tile template containing {z}/{x}/{y}.",
    );
  }
  for (const token of REQUIRED_TILE_TOKENS) {
    if (!value.includes(token)) {
      throw new Error(
        "NEXT_PUBLIC_TILE_URL must include {z}, {x} and {y} placeholders.",
      );
    }
  }
  let parsed;
  try {
    parsed = new URL(
      value
        .replaceAll("{z}", "0")
        .replaceAll("{x}", "0")
        .replaceAll("{y}", "0"),
    );
  } catch {
    throw new Error("NEXT_PUBLIC_TILE_URL is not a valid URL template.");
  }
  if (parsed.protocol === "https:") {
    return parsed.origin;
  }
  if (parsed.protocol === "http:") {
    if (production) {
      throw new Error(
        "Production builds require an https:// NEXT_PUBLIC_TILE_URL.",
      );
    }
    if (LOOPBACK_HOSTS.has(parsed.hostname)) {
      return parsed.origin;
    }
    throw new Error(
      "NEXT_PUBLIC_TILE_URL must use https:// outside local development.",
    );
  }
  throw new Error("NEXT_PUBLIC_TILE_URL must use https://.");
}

function optionalTileOrigin(raw, production) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    return resolveTileOrigin(raw, production);
  } catch {
    return null;
  }
}

function connectSources({ api, tile, production }) {
  const origins = new Set(["'self'"]);
  if (api) {
    try {
      const parsed = new URL(api);
      const wsProtocol = parsed.protocol === "https:" ? "wss:" : "ws:";
      origins.add(parsed.origin);
      origins.add(`${wsProtocol}//${parsed.host}`);
    } catch {
      // Ignore malformed API URLs here; the client surfaces config errors.
    }
  }
  const tileOrigin = optionalTileOrigin(tile, production);
  if (tileOrigin) origins.add(tileOrigin);
  return Array.from(origins).join(" ");
}

function imageSources({ tile, production }) {
  const origins = new Set(["'self'", "data:", "blob:"]);
  const tileOrigin = optionalTileOrigin(tile, production);
  if (tileOrigin) origins.add(tileOrigin);
  return Array.from(origins).join(" ");
}

export function buildContentSecurityPolicy({
  apiUrl: api,
  tileUrl: tile,
  isDevelopment: development,
}) {
  const production = !development;
  return [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${development ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    `img-src ${imageSources({ tile, production })}`,
    "font-src 'self' data:",
    `connect-src ${connectSources({ api, tile, production })}`,
    // MapLibre's production worker loads from a same-origin module URL, so
    // no blob: worker allowance (or child-src fallback) is needed.
    "worker-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

// Production builds must be configured with an https tile template.
if (!isDevelopment) {
  resolveTileOrigin(tileUrl, true);
}

const contentSecurityPolicy = buildContentSecurityPolicy({
  apiUrl,
  tileUrl,
  isDevelopment,
});

const baseSecurityHeaders = [
  { key: "Content-Security-Policy", value: contentSecurityPolicy },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(self)" },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  async headers() {
    return [
      {
        // All routes except the token-bearing join URL.
        source: "/:path((?!join(?:/|$)).*)",
        headers: [
          ...baseSecurityHeaders,
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
      {
        // Invite tokens stay in the URL for the join screen; never send the
        // full URL to another origin via Referer.
        source: "/join/:token*",
        headers: [
          ...baseSecurityHeaders,
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
