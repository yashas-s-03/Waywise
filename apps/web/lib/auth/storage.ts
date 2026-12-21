/**
 * Token storage: sessionStorage reload fallback backed by an in-memory primary
 * token in AuthManager. Never localStorage. See ADR 0006.
 */

export const AUTH_TOKEN_STORAGE_KEY = "waywise.auth.token";

export interface TokenStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export class MemoryTokenStorage implements TokenStorage {
  private readonly values = new Map<string, string>();

  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.values.set(key, value);
  }

  removeItem(key: string): void {
    this.values.delete(key);
  }
}

export function getSessionStorage(): TokenStorage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function readStoredToken(storage: TokenStorage | null): string | null {
  if (!storage) return null;
  try {
    const token = storage.getItem(AUTH_TOKEN_STORAGE_KEY);
    return token && token.trim().length > 0 ? token : null;
  } catch {
    return null;
  }
}

export function writeStoredToken(storage: TokenStorage | null, token: string): void {
  if (!storage) return;
  try {
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
  } catch {
    // Storage may be unavailable (private mode/quota); memory remains primary.
  }
}

export function clearStoredToken(storage: TokenStorage | null): void {
  if (!storage) return;
  try {
    storage.removeItem(AUTH_TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage failures; the in-memory token is cleared separately.
  }
}
