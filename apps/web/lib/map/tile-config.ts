export const DEFAULT_TILE_ATTRIBUTION = "© OpenStreetMap contributors, ODbL";

const REQUIRED_TILE_TOKENS = ["{z}", "{x}", "{y}"] as const;
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

export interface TileUrlValidation {
  ok: boolean;
  url?: string;
  origin?: string;
  error?: string;
}

export interface TileUrlValidationOptions {
  /** Production builds must use an https tile template. */
  production?: boolean;
}

const MISSING_TILE_URL_ERROR =
  "NEXT_PUBLIC_TILE_URL is not configured. Set it to an https:// tile template containing {z}/{x}/{y}.";

/**
 * Validate the raster tile template supplied through NEXT_PUBLIC_TILE_URL.
 *
 * The template is the only source of a tile host: nothing in the app falls
 * back to a built-in tile server. Production requires https; development
 * additionally allows loopback http for a local test tile server.
 */
export function validateTileUrl(
  raw: string | undefined | null,
  options: TileUrlValidationOptions = {},
): TileUrlValidation {
  const value = raw?.trim() ?? "";
  if (!value) {
    return { ok: false, error: MISSING_TILE_URL_ERROR };
  }
  for (const token of REQUIRED_TILE_TOKENS) {
    if (!value.includes(token)) {
      return {
        ok: false,
        error: "NEXT_PUBLIC_TILE_URL must include {z}, {x} and {y} placeholders.",
      };
    }
  }

  let parsed: URL;
  try {
    parsed = new URL(
      value
        .replaceAll("{z}", "0")
        .replaceAll("{x}", "0")
        .replaceAll("{y}", "0"),
    );
  } catch {
    return {
      ok: false,
      error: "NEXT_PUBLIC_TILE_URL is not a valid URL template.",
    };
  }

  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return {
      ok: false,
      error: "NEXT_PUBLIC_TILE_URL must use https://.",
    };
  }

  if (parsed.protocol === "http:") {
    if (options.production) {
      return {
        ok: false,
        error: "Production builds require an https:// NEXT_PUBLIC_TILE_URL.",
      };
    }
    if (!LOOPBACK_HOSTS.has(parsed.hostname)) {
      return {
        ok: false,
        error:
          "NEXT_PUBLIC_TILE_URL must use https:// outside local development.",
      };
    }
  }

  return { ok: true, url: value, origin: parsed.origin };
}

/** Read optional attribution text with the OSM/ODbL default. */
export function getTileAttribution(): string {
  const configured = process.env.NEXT_PUBLIC_TILE_ATTRIBUTION;
  const trimmed = configured?.trim();
  return trimmed ? trimmed : DEFAULT_TILE_ATTRIBUTION;
}

export type ResolvedTileConfig =
  | {
      ok: true;
      url: string;
      origin: string;
      attribution: string;
    }
  | {
      ok: false;
      error: string;
      attribution: string;
    };

/**
 * Resolve the runtime tile configuration. Static property reads keep Next.js
 * able to inline the NEXT_PUBLIC_* values in the client bundle.
 */
export function getTileConfig(): ResolvedTileConfig {
  const validation = validateTileUrl(process.env.NEXT_PUBLIC_TILE_URL, {
    production: process.env.NODE_ENV === "production",
  });
  const attribution = getTileAttribution();
  if (!validation.ok || !validation.url || !validation.origin) {
    return {
      ok: false,
      error: validation.error ?? MISSING_TILE_URL_ERROR,
      attribution,
    };
  }
  return {
    ok: true,
    url: validation.url,
    origin: validation.origin,
    attribution,
  };
}
