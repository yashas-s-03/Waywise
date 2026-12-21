import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AUTH_TOKEN_STORAGE_KEY,
  LAST_SESSION_ID_STORAGE_KEY,
  MemoryTokenStorage,
  clearLastSessionId,
  clearStoredIdentity,
  clearStoredToken,
  getLocalStorage,
  readLastSessionId,
  readStoredToken,
  writeLastSessionId,
  writeStoredToken,
} from "./storage";

afterEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("token storage", () => {
  it("reads, writes and clears tokens in the injected storage", () => {
    const storage = new MemoryTokenStorage();
    expect(readStoredToken(storage)).toBeNull();

    writeStoredToken(storage, "token-123");
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe("token-123");
    expect(readStoredToken(storage)).toBe("token-123");

    clearStoredToken(storage);
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(readStoredToken(storage)).toBeNull();
  });

  it("treats blank stored values as missing", () => {
    const storage = new MemoryTokenStorage();
    writeStoredToken(storage, "   ");
    expect(readStoredToken(storage)).toBeNull();

    writeLastSessionId(storage, "   ");
    expect(readLastSessionId(storage)).toBeNull();
  });

  it("uses localStorage and never sessionStorage", () => {
    const storageSet = vi.spyOn(Storage.prototype, "setItem");
    const storage = getLocalStorage();
    expect(storage).toBe(window.localStorage);

    writeStoredToken(storage, "local-token");
    writeLastSessionId(storage, "session-123");

    expect(window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(
      "local-token",
    );
    expect(window.localStorage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBe(
      "session-123",
    );
    expect(window.sessionStorage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(window.sessionStorage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBeNull();
    expect(storageSet).toHaveBeenCalledWith(
      AUTH_TOKEN_STORAGE_KEY,
      "local-token",
    );
    expect(storageSet).toHaveBeenCalledWith(
      LAST_SESSION_ID_STORAGE_KEY,
      "session-123",
    );
  });

  it("reads, writes and clears the last-session id", () => {
    const storage = new MemoryTokenStorage();
    expect(readLastSessionId(storage)).toBeNull();

    writeLastSessionId(storage, "session-123");
    expect(storage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBe("session-123");
    expect(readLastSessionId(storage)).toBe("session-123");

    clearLastSessionId(storage);
    expect(storage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBeNull();
    expect(readLastSessionId(storage)).toBeNull();
  });

  it("clears both the stored token and last-session id together", () => {
    const storage = new MemoryTokenStorage();
    writeStoredToken(storage, "token-123");
    writeLastSessionId(storage, "session-123");

    clearStoredIdentity(storage);

    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(storage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBeNull();
  });

  it("handles unavailable or throwing storage safely", () => {
    const throwingStorage = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
      removeItem: () => {
        throw new Error("denied");
      },
    };

    expect(() => writeStoredToken(throwingStorage, "token")).not.toThrow();
    expect(readStoredToken(throwingStorage)).toBeNull();
    expect(() => clearStoredToken(throwingStorage)).not.toThrow();
    expect(() => writeLastSessionId(throwingStorage, "session")).not.toThrow();
    expect(readLastSessionId(throwingStorage)).toBeNull();
    expect(() => clearLastSessionId(throwingStorage)).not.toThrow();
    expect(() => clearStoredIdentity(throwingStorage)).not.toThrow();
    expect(readStoredToken(null)).toBeNull();
    expect(readLastSessionId(null)).toBeNull();
    expect(() => writeStoredToken(null, "token")).not.toThrow();
    expect(() => writeLastSessionId(null, "session")).not.toThrow();
    expect(() => clearStoredToken(null)).not.toThrow();
    expect(() => clearLastSessionId(null)).not.toThrow();
    expect(() => clearStoredIdentity(null)).not.toThrow();
  });
});
