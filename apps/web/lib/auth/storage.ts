/**
 * Browser persistence for the in-memory primary token in AuthManager.
 *
 * localStorage is shared across tabs and survives browser restarts, so stored
 * tokens are accepted only while their `auth_time` is within the 24-hour cap
 * (enforced in AuthManager). See ADR 0006.
 */

export const AUTH_TOKEN_STORAGE_KEY = "waywise.auth.token";
export const LAST_SESSION_ID_STORAGE_KEY = "waywise.lastSessionId";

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

export function getLocalStorage(): TokenStorage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function readStorageItem(
  storage: TokenStorage | null,
  key: string,
): string | null {
  if (!storage) return null;
  try {
    const value = storage.getItem(key);
    return value && value.trim().length > 0 ? value : null;
  } catch {
    return null;
  }
}

function writeStorageItem(
  storage: TokenStorage | null,
  key: string,
  value: string,
): void {
  if (!storage) return;
  try {
    storage.setItem(key, value);
  } catch {
    // Storage may be unavailable (private mode/quota); memory remains primary.
  }
}

function removeStorageItem(storage: TokenStorage | null, key: string): void {
  if (!storage) return;
  try {
    storage.removeItem(key);
  } catch {
    // Ignore storage failures; the in-memory token is cleared separately.
  }
}

export function readStoredToken(storage: TokenStorage | null): string | null {
  return readStorageItem(storage, AUTH_TOKEN_STORAGE_KEY);
}

export function writeStoredToken(storage: TokenStorage | null, token: string): void {
  writeStorageItem(storage, AUTH_TOKEN_STORAGE_KEY, token);
}

export function clearStoredToken(storage: TokenStorage | null): void {
  removeStorageItem(storage, AUTH_TOKEN_STORAGE_KEY);
}

export function readLastSessionId(
  storage: TokenStorage | null,
): string | null {
  return readStorageItem(storage, LAST_SESSION_ID_STORAGE_KEY);
}

export function writeLastSessionId(
  storage: TokenStorage | null,
  sessionId: string,
): void {
  writeStorageItem(storage, LAST_SESSION_ID_STORAGE_KEY, sessionId);
}

export function clearLastSessionId(storage: TokenStorage | null): void {
  removeStorageItem(storage, LAST_SESSION_ID_STORAGE_KEY);
}

export function clearStoredIdentity(storage: TokenStorage | null): void {
  clearStoredToken(storage);
  clearLastSessionId(storage);
}
