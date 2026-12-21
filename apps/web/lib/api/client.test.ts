import { describe, expect, it, vi } from "vitest";

import type { AuthManager } from "@/lib/auth/auth-manager";

import { ApiClient } from "./client";
import { ApiError } from "./errors";

function makeAuth(token = "token-1", refreshed = "token-2"): {
  auth: AuthManager;
  getToken: ReturnType<typeof vi.fn>;
  forceRefresh: ReturnType<typeof vi.fn>;
} {
  const getToken = vi.fn().mockResolvedValue(token);
  const forceRefresh = vi.fn().mockResolvedValue(refreshed);
  return {
    auth: { getToken, forceRefresh } as unknown as AuthManager,
    getToken,
    forceRefresh,
  };
}

describe("ApiClient", () => {
  it("sends the bearer token and JSON body, and parses typed JSON", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: "session-1", status: "active" }), {
        status: 200,
      }),
    );
    const { auth, getToken } = makeAuth("token-1");
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test/",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const result = await client.request<{ id: string; status: string }>(
      "/sessions/session-1",
      { method: "POST", body: { origin: { lat: 1, lon: 2 } } },
    );

    expect(result).toEqual({ id: "session-1", status: "active" });
    expect(getToken).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api.test/sessions/session-1");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Authorization")).toBe(
      "Bearer token-1",
    );
    expect(new Headers(init.headers).get("Content-Type")).toBe(
      "application/json",
    );
    expect(init.body).toBe(JSON.stringify({ origin: { lat: 1, lon: 2 } }));
  });

  it("retries once after a 401 using a refreshed token", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: { code: "invalid_token", message: "Invalid token" },
          }),
          { status: 401 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), { status: 200 }),
      );
    const { auth, forceRefresh } = makeAuth("old-token", "new-token");
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const result = await client.request<{ ok: boolean }>("/sessions");

    expect(result).toEqual({ ok: true });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(forceRefresh).toHaveBeenCalledTimes(1);
    const firstHeaders = new Headers(
      (fetchImpl.mock.calls[0] as [string, RequestInit])[1].headers,
    );
    const secondHeaders = new Headers(
      (fetchImpl.mock.calls[1] as [string, RequestInit])[1].headers,
    );
    expect(firstHeaders.get("Authorization")).toBe("Bearer old-token");
    expect(secondHeaders.get("Authorization")).toBe("Bearer new-token");
  });

  it("does not refresh a second time when the retry also returns 401", async () => {
    const fetchImpl = vi.fn().mockImplementation(
      async () =>
        new Response(
          JSON.stringify({
            detail: { code: "token_expired", message: "Token expired" },
          }),
          { status: 401 },
        ),
    );
    const { auth, forceRefresh } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.request("/sessions")).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      code: "token_expired",
      message: "Token expired",
    });
    expect(forceRefresh).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it("maps backend error responses to ApiError", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: { code: "session_ended", message: "Session is no longer active" },
        }),
        { status: 409 },
      ),
    );
    const { auth } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const error = await client.request("/sessions/s1/proposals").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 409,
      code: "session_ended",
      message: "Session is no longer active",
    });
  });

  it("maps fetch failures to ApiError network_error", async () => {
    const fetchImpl = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    const { auth } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.request("/sessions")).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "network_error",
    });
  });

  it("maps invalid JSON on a successful response to invalid_response", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValue(new Response("not json", { status: 200 }));
    const { auth } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.request("/sessions")).rejects.toMatchObject({
      name: "ApiError",
      status: 200,
      code: "invalid_response",
    });
  });

  it("does not authenticate public requests", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ session_id: "s1" }), { status: 200 }),
    );
    const { auth, getToken } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const result = await client.getInvitePublic("invite-token");

    expect(result).toEqual({ session_id: "s1" });
    expect(getToken).not.toHaveBeenCalled();
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api.test/invites/invite-token/public");
    expect(new Headers(init.headers).get("Authorization")).toBeNull();
  });

  it("rethrows abort errors unchanged", async () => {
    const abortError = new DOMException("Aborted", "AbortError");
    const fetchImpl = vi.fn().mockRejectedValue(abortError);
    const { auth } = makeAuth();
    const client = new ApiClient(auth, {
      baseUrl: "http://api.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.request("/sessions")).rejects.toBe(abortError);
  });
});
