import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthManager } from "@/lib/auth/auth-manager";
import {
  LAST_SESSION_ID_STORAGE_KEY,
  getLocalStorage,
  writeLastSessionId,
  writeStoredToken,
} from "@/lib/auth/storage";
import { initialRealtimeState } from "@/lib/realtime/reducer";
import { makeToken } from "@/test/helpers";

import { SessionView } from "./session-view";

const replace = vi.fn();
const push = vi.fn();
const getSession = vi.fn();
const resync = vi.fn().mockResolvedValue(undefined);
let auth: AuthManager | null = null;

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push }),
}));

vi.mock("@/lib/web-client", () => ({
  getWebClient: () => ({
    auth,
    api: { getSession },
  }),
}));

vi.mock("@/lib/realtime/use-session-realtime", () => ({
  useSessionRealtime: () => ({
    state: initialRealtimeState,
    connection: "connecting",
    error: null,
    resync,
  }),
}));

beforeEach(() => {
  replace.mockReset();
  push.mockReset();
  getSession.mockReset();
  resync.mockReset();
  window.localStorage.clear();
  window.sessionStorage.clear();
  const now = Math.floor(Date.now() / 1000);
  writeStoredToken(
    getLocalStorage(),
    makeToken({
      sub: "host-1",
      iat: now,
      auth_time: now,
      exp: now + 1800,
    }),
  );
  writeLastSessionId(getLocalStorage(), "session-1");
  auth = new AuthManager({
    baseUrl: "http://api.test",
    fetchImpl: vi.fn() as unknown as typeof fetch,
    storage: getLocalStorage(),
    now: () => Date.now(),
  });
  getSession.mockResolvedValue({
    id: "session-1",
    host_id: "host-1",
    guest_id: null,
    status: "active",
    version: 1,
  });
});

afterEach(() => {
  auth?.dispose();
  auth = null;
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("SessionView", () => {
  it("Sign out on this device clears the stored token and last-session id and returns home", async () => {
    const user = userEvent.setup();
    render(<SessionView sessionId="session-1" />);

    await screen.findByText("You are the host");
    expect(
      screen.getByText(
        "This device cannot get back into the session afterwards.",
      ),
    ).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: "Sign out on this device" }),
    );

    await waitFor(() => {
      expect(replace).toHaveBeenCalledWith("/");
    });
    expect(auth?.getTokenSync()).toBeNull();
    expect(window.localStorage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBeNull();
    expect(auth?.getSnapshot().hasToken).toBe(false);
    expect(push).not.toHaveBeenCalled();
  });
});
