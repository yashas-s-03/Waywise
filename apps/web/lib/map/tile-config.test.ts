import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_TILE_ATTRIBUTION,
  getTileAttribution,
  getTileConfig,
  validateTileUrl,
} from "./tile-config";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("validateTileUrl", () => {
  it("accepts https templates and derives their origin", () => {
    expect(
      validateTileUrl("https://tiles.example.test/{z}/{x}/{y}.png"),
    ).toEqual({
      ok: true,
      url: "https://tiles.example.test/{z}/{x}/{y}.png",
      origin: "https://tiles.example.test",
    });
    expect(
      validateTileUrl(
        "  https://tiles.example.test:8443/raster/{z}/{x}/{y}.png?style=light  ",
      ),
    ).toEqual({
      ok: true,
      url: "https://tiles.example.test:8443/raster/{z}/{x}/{y}.png?style=light",
      origin: "https://tiles.example.test:8443",
    });
  });

  it("rejects a missing, incomplete, or malformed template", () => {
    expect(validateTileUrl(undefined).ok).toBe(false);
    expect(validateTileUrl("").ok).toBe(false);
    expect(validateTileUrl("   ").ok).toBe(false);
    expect(validateTileUrl("https://tiles.example.test/{z}/{x}.png")).toEqual({
      ok: false,
      error: "NEXT_PUBLIC_TILE_URL must include {z}, {x} and {y} placeholders.",
    });
    expect(validateTileUrl("not a url {z} {x} {y}").ok).toBe(false);
    expect(validateTileUrl("ftp://tiles.example.test/{z}/{x}/{y}.png")).toEqual(
      {
        ok: false,
        error: "NEXT_PUBLIC_TILE_URL must use https://.",
      },
    );
  });

  it("allows loopback http only outside production", () => {
    expect(
      validateTileUrl("http://127.0.0.1:3443/{z}/{x}/{y}.png"),
    ).toMatchObject({ ok: true, origin: "http://127.0.0.1:3443" });
    expect(
      validateTileUrl("http://localhost:3443/{z}/{x}/{y}.png"),
    ).toMatchObject({ ok: true, origin: "http://localhost:3443" });
    expect(
      validateTileUrl("http://127.0.0.1:3443/{z}/{x}/{y}.png", {
        production: true,
      }),
    ).toEqual({
      ok: false,
      error: "Production builds require an https:// NEXT_PUBLIC_TILE_URL.",
    });
    expect(
      validateTileUrl("http://tiles.example.test/{z}/{x}/{y}.png"),
    ).toEqual({
      ok: false,
      error: "NEXT_PUBLIC_TILE_URL must use https:// outside local development.",
    });
  });
});

describe("tile attribution and runtime config", () => {
  it("defaults attribution to the OSM ODbL line", () => {
    expect(DEFAULT_TILE_ATTRIBUTION).toBe(
      "© OpenStreetMap contributors, ODbL",
    );
    vi.stubEnv("NEXT_PUBLIC_TILE_ATTRIBUTION", "");
    expect(getTileAttribution()).toBe(DEFAULT_TILE_ATTRIBUTION);
    vi.stubEnv("NEXT_PUBLIC_TILE_ATTRIBUTION", "  Custom attribution  ");
    expect(getTileAttribution()).toBe("Custom attribution");
  });

  it("returns the configured tile URL/origin/attribution", () => {
    vi.stubEnv(
      "NEXT_PUBLIC_TILE_URL",
      "https://tiles.example.test/{z}/{x}/{y}.png",
    );
    vi.stubEnv("NEXT_PUBLIC_TILE_ATTRIBUTION", "© Example Maps");
    expect(getTileConfig()).toEqual({
      ok: true,
      url: "https://tiles.example.test/{z}/{x}/{y}.png",
      origin: "https://tiles.example.test",
      attribution: "© Example Maps",
    });
  });

  it("fails clearly when the tile URL is missing or invalid", () => {
    vi.stubEnv("NEXT_PUBLIC_TILE_URL", "");
    const missing = getTileConfig();
    expect(missing.ok).toBe(false);
    if (!missing.ok) {
      expect(missing.error).toMatch(/NEXT_PUBLIC_TILE_URL is not configured/);
      expect(missing.attribution).toBe(DEFAULT_TILE_ATTRIBUTION);
    }

    vi.stubEnv("NEXT_PUBLIC_TILE_URL", "https://tiles.example.test/{z}.png");
    const invalid = getTileConfig();
    expect(invalid.ok).toBe(false);
    if (!invalid.ok) {
      expect(invalid.error).toMatch(/\{z\}, \{x\} and \{y\}/);
    }
  });
});
