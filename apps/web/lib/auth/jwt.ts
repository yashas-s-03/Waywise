/** JWT payload decoding for client expiry scheduling. No signature trust. */

export interface JwtClaims {
  sub?: string;
  iat?: number;
  exp?: number;
  auth_time?: number;
}

function base64UrlDecode(input: string): string | null {
  try {
    const normalized = input.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function decodeJwtClaims(token: string): JwtClaims | null {
  const parts = token.split(".");
  if (parts.length !== 3) {
    return null;
  }
  const decoded = base64UrlDecode(parts[1]);
  if (decoded === null) {
    return null;
  }
  try {
    const parsed = JSON.parse(decoded) as unknown;
    if (!isRecord(parsed)) {
      return null;
    }
    const claims: JwtClaims = {};
    if (typeof parsed.sub === "string") claims.sub = parsed.sub;
    if (typeof parsed.iat === "number" && Number.isFinite(parsed.iat)) {
      claims.iat = parsed.iat;
    }
    if (typeof parsed.exp === "number" && Number.isFinite(parsed.exp)) {
      claims.exp = parsed.exp;
    }
    if (typeof parsed.auth_time === "number" && Number.isFinite(parsed.auth_time)) {
      claims.auth_time = parsed.auth_time;
    }
    return claims;
  } catch {
    return null;
  }
}

export function getJwtUserId(token: string): string | null {
  const sub = decodeJwtClaims(token)?.sub;
  return typeof sub === "string" && sub.length > 0 ? sub : null;
}

export function getJwtExpiryMs(token: string): number | null {
  const exp = decodeJwtClaims(token)?.exp;
  return exp === undefined ? null : exp * 1000;
}

export function getJwtAuthTimeMs(token: string): number | null {
  const authTime = decodeJwtClaims(token)?.auth_time;
  return authTime === undefined ? null : authTime * 1000;
}
