const configured = process.env.NEXT_PUBLIC_API_URL;

/**
 * API base URL, sourced only from NEXT_PUBLIC_API_URL.
 *
 * Kept behind a function so browser bundles read the statically inlined
 * value without any hard-coded deployment fallback.
 */
export function getApiBaseUrl(): string {
  if (!configured || !configured.trim()) {
    throw new Error("NEXT_PUBLIC_API_URL is not configured");
  }
  return configured.replace(/\/+$/, "");
}

/** Derive the WebSocket base URL from the single API base URL. */
export function getWsBaseUrl(): string {
  const url = new URL(getApiBaseUrl());
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = url.pathname.replace(/\/+$/, "");
  url.search = "";
  url.hash = "";
  return url.toString().replace(/\/+$/, "");
}
