import { afterEach, describe, expect, it, vi } from "vitest";

type Header = { key: string; value: string };

function headerMap(headers: Header[]): Map<string, string> {
  return new Map(headers.map(({ key, value }) => [key, value]));
}

function directiveTokens(policy: string, name: string): string[] {
  const directive = policy
    .split(";")
    .map((part) => part.trim())
    .find((part) => part === name || part.startsWith(`${name} `));
  return directive ? directive.split(/\s+/).slice(1) : [];
}

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

describe("next.config security headers", () => {
  it("derives CSP from configured API and tile origins without broad https:", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.waywise.test");
    vi.stubEnv(
      "NEXT_PUBLIC_TILE_URL",
      "https://tiles.example.test/{z}/{x}/{y}.png",
    );
    vi.resetModules();
    const module = await import("../next.config.mjs");
    const config = module.default;
    const buildHeaders = config.headers;
    if (!buildHeaders) throw new Error("next config has no headers()");
    const routes = await buildHeaders();
    expect(routes).toHaveLength(2);

    const general = routes.find(
      (route) => route.source !== "/join/:token*",
    );
    const join = routes.find((route) => route.source === "/join/:token*");
    expect(join).toBeDefined();
    expect(join?.headers.find((h) => h.key === "Referrer-Policy")?.value).toBe(
      "no-referrer",
    );
    const generalHeaders = headerMap(general?.headers ?? []);
    expect(generalHeaders.get("Referrer-Policy")).toBe(
      "strict-origin-when-cross-origin",
    );
    expect(generalHeaders.get("X-Content-Type-Options")).toBe("nosniff");
    expect(generalHeaders.get("X-Frame-Options")).toBe("DENY");
    expect(generalHeaders.get("Permissions-Policy")).toContain(
      "camera=(), microphone=(), geolocation=(self)",
    );

    const policy = generalHeaders.get("Content-Security-Policy") ?? "";
    expect(directiveTokens(policy, "img-src")).toEqual(
      expect.arrayContaining([
        "'self'",
        "data:",
        "blob:",
        "https://tiles.example.test",
      ]),
    );
    expect(directiveTokens(policy, "img-src")).not.toContain("https:");
    expect(directiveTokens(policy, "connect-src")).toEqual(
      expect.arrayContaining([
        "'self'",
        "https://api.waywise.test",
        "wss://api.waywise.test",
        "https://tiles.example.test",
      ]),
    );
    expect(directiveTokens(policy, "connect-src")).not.toContain("https:");
    expect(directiveTokens(policy, "worker-src")).toEqual(["'self'"]);
    expect(directiveTokens(policy, "child-src")).toEqual([]);
    expect(directiveTokens(policy, "object-src")).toEqual(["'none'"]);
    expect(directiveTokens(policy, "base-uri")).toEqual(["'self'"]);
    expect(directiveTokens(policy, "frame-ancestors")).toEqual(["'none'"]);
  });

  it("keeps no-referrer only on the token-bearing join route", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "http://127.0.0.1:8000");
    vi.stubEnv(
      "NEXT_PUBLIC_TILE_URL",
      "https://127.0.0.1:3443/{z}/{x}/{y}.png",
    );
    vi.resetModules();
    const module = await import("../next.config.mjs");
    const buildHeaders = module.default.headers;
    if (!buildHeaders) throw new Error("next config has no headers()");
    const routes = await buildHeaders();

    const general = routes.find((route) => route.source !== "/join/:token*");
    const join = routes.find((route) => route.source === "/join/:token*");
    expect(join?.source).toBe("/join/:token*");
    expect(headerMap(join?.headers ?? []).get("Referrer-Policy")).toBe(
      "no-referrer",
    );
    expect(headerMap(general?.headers ?? []).get("Referrer-Policy")).toBe(
      "strict-origin-when-cross-origin",
    );
    expect(headerMap(join?.headers ?? []).get("Content-Security-Policy")).toBe(
      headerMap(general?.headers ?? []).get("Content-Security-Policy"),
    );
  });

  it("rejects http or malformed tile templates for production CSP origins", async () => {
    vi.resetModules();
    const module = await import("../next.config.mjs");
    expect(() =>
      module.resolveTileOrigin(
        "http://tiles.example.test/{z}/{x}/{y}.png",
        true,
      ),
    ).toThrow(/https:\/\//);
    expect(() =>
      module.resolveTileOrigin(
        "https://tiles.example.test/{z}/{x}.png",
        true,
      ),
    ).toThrow(/\{z\}, \{x\} and \{y\}/);
    expect(() => module.resolveTileOrigin("", true)).toThrow(
      /must be set/,
    );
    expect(() =>
      module.resolveTileOrigin(
        "http://127.0.0.1:3443/{z}/{x}/{y}.png",
        true,
      ),
    ).toThrow(/https:\/\//);
    expect(
      module.resolveTileOrigin(
        "http://127.0.0.1:3443/{z}/{x}/{y}.png",
        false,
      ),
    ).toBe("http://127.0.0.1:3443");
  });
});
