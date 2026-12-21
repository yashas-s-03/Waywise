import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AUTH_TOKEN_STORAGE_KEY,
  MemoryTokenStorage,
  clearStoredToken,
  getSessionStorage,
  readStoredToken,
  writeStoredToken,
} from "./storage";

afterEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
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
  });

  it("uses sessionStorage and never localStorage", () => {
    const sessionSet = vi.spyOn(Storage.prototype, "setItem");
    const storage = getSessionStorage();
    expect(storage).toBe(window.sessionStorage);

    writeStoredToken(storage, "session-token");

    expect(window.sessionStorage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(
      "session-token",
    );
    expect(window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(sessionSet).toHaveBeenCalledWith(
      AUTH_TOKEN_STORAGE_KEY,
      "session-token",
    );
    sessionSet.mockRestore();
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
    expect(readStoredToken(null)).toBeNull();
    expect(() => writeStoredToken(null, "token")).not.toThrow();
    expect(() => clearStoredToken(null)).not.toThrow();
  });
});
