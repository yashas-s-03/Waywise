import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { makeToken } from "@/test/helpers";

import {
  AuthManager,
  MAX_PERSISTED_AUTH_AGE_MS,
} from "./auth-manager";
import {
  AUTH_TOKEN_STORAGE_KEY,
  LAST_SESSION_ID_STORAGE_KEY,
  MemoryTokenStorage,
  writeLastSessionId,
} from "./storage";

const BASE_TIME = new Date("2026-12-21T10:00:00Z");

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function makeFetch(...responses: Response[]) {
  const queue = [...responses];
  return vi.fn().mockImplementation(async () => {
    const next = queue.shift();
    if (!next) throw new Error("unexpected fetch");
    return next;
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(BASE_TIME);
  window.sessionStorage.clear();
  window.localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

describe("AuthManager", () => {
  it("authenticates anonymously on first use and stores only a localStorage fallback", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const fetchImpl = makeFetch(
      jsonResponse({ token, user_id: "user-1" }),
    );
    const storage = new MemoryTokenStorage();
    const consoleSpies = [
      vi.spyOn(console, "log").mockImplementation(() => {}),
      vi.spyOn(console, "warn").mockImplementation(() => {}),
      vi.spyOn(console, "error").mockImplementation(() => {}),
      vi.spyOn(console, "info").mockImplementation(() => {}),
      vi.spyOn(console, "debug").mockImplementation(() => {}),
    ];
    const manager = new AuthManager({
      baseUrl: "http://api.test/",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(await manager.getToken()).toBe(token);

    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api.test/auth/anonymous");
    expect(init.method).toBe("POST");
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(token);
    expect(manager.getUserIdSync()).toBe("user-1");

    const logged = consoleSpies.flatMap((spy) =>
      spy.mock.calls.flat().map((value) => String(value)),
    );
    expect(logged.some((entry) => entry.includes(token))).toBe(false);
  });

  it("deduplicates concurrent anonymous authentication", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const deferred: { resolve: ((response: Response) => void) | null } = {
      resolve: null,
    };
    const fetchImpl = vi.fn().mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          deferred.resolve = resolve;
        }),
    );
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage: new MemoryTokenStorage(),
      now: () => Date.now(),
    });

    const first = manager.getToken();
    const second = manager.getToken();
    await Promise.resolve();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(deferred.resolve).not.toBeNull();
    deferred.resolve?.(jsonResponse({ token, user_id: "user-1" }));

    await expect(first).resolves.toBe(token);
    await expect(second).resolves.toBe(token);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("reuses a valid reload fallback token without fetching", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    const fetchImpl = makeFetch();
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(await manager.getToken()).toBe(token);
    expect(manager.getUserIdSync()).toBe("user-1");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("clears a stored token older than the 24-hour auth_time cap and re-authenticates", async () => {
    const now = Math.floor(Date.now() / 1000);
    const expiredToken = makeToken({
      sub: "old-user",
      iat: now,
      auth_time: now - MAX_PERSISTED_AUTH_AGE_MS / 1000 - 1,
      exp: now + 1800,
    });
    const freshToken = makeToken({
      sub: "new-user",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, expiredToken);
    const fetchImpl = makeFetch(
      jsonResponse({ token: freshToken, user_id: "new-user" }),
    );
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(manager.getTokenSync()).toBeNull();
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();

    expect(await manager.getToken()).toBe(freshToken);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(fetchImpl.mock.calls[0]?.[0]).toBe("http://api.test/auth/anonymous");
    expect(manager.getUserIdSync()).toBe("new-user");
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(freshToken);
  });

  it("accepts a stored token whose auth_time is still inside the 24-hour cap", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now - MAX_PERSISTED_AUTH_AGE_MS / 1000 + 60,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    const fetchImpl = makeFetch();
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(await manager.getToken()).toBe(token);
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(token);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("clears a stored token missing auth_time", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: makeFetch() as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(manager.getTokenSync()).toBeNull();
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
  });

  it.each(["auth_max_exceeded", "unknown_user", "invalid_signature"])(
    "deletes the stored token when refresh fails with %s",
    async (code) => {
      const now = Math.floor(Date.now() / 1000);
      const token = makeToken({
        sub: "user-1",
        iat: now,
        auth_time: now,
        exp: now + 1800,
      });
      const storage = new MemoryTokenStorage();
      storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
      const fetchImpl = makeFetch(
        jsonResponse(
          {
            detail: {
              code,
              message: "Refresh rejected",
            },
          },
          401,
        ),
      );
      const manager = new AuthManager({
        baseUrl: "http://api.test",
        fetchImpl: fetchImpl as unknown as typeof fetch,
        storage,
        now: () => Date.now(),
      });

      await expect(manager.forceRefresh()).rejects.toMatchObject({
        status: 401,
        code,
      });
      expect(manager.getTokenSync()).toBeNull();
      expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    },
  );

  it("leave clears both the stored token and the last-session id", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    writeLastSessionId(storage, "session-123");
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: makeFetch() as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(manager.getTokenSync()).toBe(token);
    manager.leave();

    expect(manager.getTokenSync()).toBeNull();
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(storage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBeNull();
  });

  it("clears malformed stored tokens", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, "not-a-jwt");
    const fetchImpl = makeFetch(jsonResponse({ token, user_id: "user-1" }));
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    expect(manager.getTokenSync()).toBeNull();
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
    expect(await manager.getToken()).toBe(token);
  });

  it("refreshes proactively about five minutes before expiry", async () => {
    const now = Math.floor(Date.now() / 1000);
    const first = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const second = makeToken({
      sub: "user-1",
      iat: now + 1500,
      auth_time: now,
      exp: now + 3300,
    });
    const fetchImpl = makeFetch(
      jsonResponse({ token: first, user_id: "user-1" }),
      jsonResponse({ token: second, user_id: "user-1" }),
    );
    const storage = new MemoryTokenStorage();
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    await manager.getToken();
    expect(fetchImpl).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1500 * 1000 - 1000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    const [url, init] = fetchImpl.mock.calls[1] as [string, RequestInit];
    expect(url).toBe("http://api.test/auth/refresh");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Authorization")).toBe(
      `Bearer ${first}`,
    );
    expect(manager.getTokenSync()).toBe(second);
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBe(second);
  });

  it("clears identity when a forced refresh is rejected with 401", async () => {
    const now = Math.floor(Date.now() / 1000);
    const token = makeToken({
      sub: "user-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    });
    const storage = new MemoryTokenStorage();
    storage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    const fetchImpl = makeFetch(
      jsonResponse(
        {
          detail: {
            code: "token_expired",
            message: "Token expired beyond the refresh window",
          },
        },
        401,
      ),
    );
    const manager = new AuthManager({
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      storage,
      now: () => Date.now(),
    });

    await expect(manager.forceRefresh()).rejects.toMatchObject({
      status: 401,
      code: "token_expired",
    });
    expect(manager.getTokenSync()).toBeNull();
    expect(storage.getItem(AUTH_TOKEN_STORAGE_KEY)).toBeNull();
  });
});
