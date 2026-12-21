import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import {
  LAST_SESSION_ID_STORAGE_KEY,
  getLocalStorage,
  readLastSessionId,
  writeLastSessionId,
} from "@/lib/auth/storage";

import { ReturnToSession } from "./return-to-session";

const getSession = vi.fn();

vi.mock("@/lib/web-client", () => ({
  getWebClient: () => ({
    api: { getSession },
  }),
}));

const session = {
  id: "session-1",
  host_id: "host-1",
  guest_id: "guest-1",
  status: "active",
  version: 1,
};

beforeEach(() => {
  getSession.mockReset();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("ReturnToSession", () => {
  it("does nothing when no last-session id is stored", () => {
    render(<ReturnToSession />);

    expect(getSession).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("link", { name: "Return to your session" }),
    ).not.toBeInTheDocument();
    expect(readLastSessionId(getLocalStorage())).toBeNull();
  });

  it("shows a return link when the stored session is reachable", async () => {
    writeLastSessionId(getLocalStorage(), "session-1");
    getSession.mockResolvedValue(session);
    render(<ReturnToSession />);

    const link = await screen.findByRole("link", {
      name: "Return to your session",
    });
    expect(link).toHaveAttribute("href", "/s/session-1");
    expect(getSession).toHaveBeenCalledWith("session-1");
    expect(window.localStorage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBe(
      "session-1",
    );
  });

  it.each([403, 404])(
    "clears the stored session id on HTTP %s",
    async (status) => {
      writeLastSessionId(getLocalStorage(), "session-1");
      getSession.mockRejectedValue(
        new ApiError(status, status === 403 ? "forbidden" : "not_found", "no access"),
      );
      render(<ReturnToSession />);

      await waitFor(() => {
        expect(getSession).toHaveBeenCalledWith("session-1");
        expect(
          window.localStorage.getItem(LAST_SESSION_ID_STORAGE_KEY),
        ).toBeNull();
      });
      expect(
        screen.queryByRole("link", { name: "Return to your session" }),
      ).not.toBeInTheDocument();
    },
  );

  it("keeps the stored session id when the check fails with another error", async () => {
    writeLastSessionId(getLocalStorage(), "session-1");
    getSession.mockRejectedValue(
      new ApiError(500, "http_error", "Something went wrong."),
    );
    render(<ReturnToSession />);

    await waitFor(() => {
      expect(getSession).toHaveBeenCalledWith("session-1");
    });
    expect(window.localStorage.getItem(LAST_SESSION_ID_STORAGE_KEY)).toBe(
      "session-1",
    );
    expect(
      screen.queryByRole("link", { name: "Return to your session" }),
    ).not.toBeInTheDocument();
  });
});
