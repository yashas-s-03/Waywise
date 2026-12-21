import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConnectionBanner } from "./connection-banner";

describe("ConnectionBanner", () => {
  it("announces live, connecting, reconnecting and failed states", () => {
    const { rerender } = render(
      <ConnectionBanner connection="connecting" error={null} />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Connecting");
    expect(screen.getByRole("status")).toHaveAttribute(
      "data-connection",
      "connecting",
    );

    rerender(<ConnectionBanner connection="live" error={null} />);
    expect(screen.getByRole("status")).toHaveTextContent("Live");
    expect(screen.getByRole("status")).toHaveAttribute(
      "data-connection",
      "live",
    );

    rerender(<ConnectionBanner connection="reconnecting" error={null} />);
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting");
    expect(screen.getByRole("status")).toHaveTextContent(/may be out of date/i);

    rerender(
      <ConnectionBanner
        connection="failed"
        error="You do not have access to this session."
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Connection failed");
    expect(screen.getByRole("status")).toHaveTextContent(
      "You do not have access to this session.",
    );
  });
});
