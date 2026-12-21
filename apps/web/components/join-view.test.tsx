import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";

import { JoinView } from "./join-view";

const replace = vi.fn();
const push = vi.fn();
const getInvitePublic = vi.fn();
const joinSession = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push }),
}));

vi.mock("@/lib/web-client", () => ({
  getWebClient: () => ({
    api: { getInvitePublic, joinSession },
  }),
}));

const preview = {
  host_display_name: "Your host",
  purpose: "wants to guide your route",
  session_id: "session-1",
};

beforeEach(() => {
  replace.mockReset();
  push.mockReset();
  getInvitePublic.mockReset();
  joinSession.mockReset();
  getInvitePublic.mockResolvedValue(preview);
  joinSession.mockResolvedValue({
    id: "session-1",
    host_id: "host-1",
    guest_id: "guest-1",
    status: "active",
    version: 1,
  });
});

describe("JoinView", () => {
  it("shows the public preview, explains permissions and joining replaces the invite URL", async () => {
    const user = userEvent.setup();
    render(<JoinView token="invite-token-123" />);

    expect(
      await screen.findByText(
        (_, element) =>
          element?.tagName === "P" &&
          element.textContent === "Your host wants to guide your route.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/no map, route editor/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Join session" }));

    await waitFor(() => {
      expect(joinSession).toHaveBeenCalledWith("session-1", "invite-token-123");
    });
    await waitFor(() => {
      expect(replace).toHaveBeenCalledWith("/s/session-1");
    });
    expect(replace).toHaveBeenCalledTimes(1);
    expect(replace.mock.calls[0]?.[0]).not.toContain("invite-token-123");
    expect(push).not.toHaveBeenCalled();
  });

  it("shows an error and stays on the invite page when joining fails", async () => {
    const user = userEvent.setup();
    joinSession.mockRejectedValue(
      new ApiError(409, "session_ended", "Session is no longer active"),
    );
    render(<JoinView token="invite-token-123" />);

    await screen.findByText(
      (_, element) =>
        element?.tagName === "P" &&
        element.textContent === "Your host wants to guide your route.",
    );
    await user.click(screen.getByRole("button", { name: "Join session" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Session is no longer active",
    );
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows a generic error for an unknown invite preview failure", async () => {
    getInvitePublic.mockRejectedValue(
      new ApiError(404, "not_found", "The requested resource was not found."),
    );
    render(<JoinView token="bad-token" />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The requested resource was not found.",
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });
});
