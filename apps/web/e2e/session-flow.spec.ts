import { expect, test } from "@playwright/test";

test("host creates a session and the guest receives and accepts a live proposal", async ({
  browser,
}) => {
  const hostContext = await browser.newContext({
    baseURL: "http://localhost:3000",
  });
  const guestContext = await browser.newContext({
    baseURL: "http://localhost:3000",
  });
  const hostPage = await hostContext.newPage();
  const guestPage = await guestContext.newPage();

  const hostErrors: string[] = [];
  const guestErrors: string[] = [];
  hostPage.on("pageerror", (error) => hostErrors.push(String(error)));
  guestPage.on("pageerror", (error) => guestErrors.push(String(error)));

  try {
    await hostPage.goto("/");
    await expect(
      hostPage.getByText(
        "Waywise lets a host propose route changes and a guest accept or decline them in a shared session.",
      ),
    ).toBeVisible();
    await expect(
      hostPage.getByText("© OpenStreetMap contributors, ODbL"),
    ).toBeVisible();

    await hostPage.getByRole("link", { name: "Start a session" }).click();
    await expect(hostPage).toHaveURL(/\/host\/new$/);

    await hostPage.getByRole("button", { name: "Create session" }).click();
    const inviteInput = hostPage.getByLabel("Invite link");
    await expect(inviteInput).toBeVisible();
    const inviteUrl = await inviteInput.inputValue();
    expect(inviteUrl).toMatch(/^http:\/\/localhost:3000\/join\/[0-9a-f]+$/);
    await expect(hostPage.getByText(/Invite expires/)).toBeVisible();

    await guestPage.goto(inviteUrl);
    await expect(
      guestPage.getByText("Your host wants to guide your route."),
    ).toBeVisible();
    await expect(
      guestPage.getByText(
        "The host can propose route changes and road closures for this session. As the guest, you review proposals and choose to accept or decline them.",
      ),
    ).toBeVisible();
    await expect(
      guestPage.getByText(/no map, route editor, or turn-by-turn/i),
    ).toBeVisible();

    await guestPage.getByRole("button", { name: "Join session" }).click();
    await expect(guestPage).toHaveURL(/\/s\/[0-9a-f-]+$/);
    const sessionUrl = guestPage.url();
    expect(sessionUrl).not.toContain("/join/");
    expect(sessionUrl).not.toContain(inviteUrl.split("/join/")[1] ?? "");

    await expect(
      guestPage.getByText("You are the guest"),
    ).toBeVisible();
    await expect(
      guestPage.locator('[data-connection="live"]'),
    ).toBeVisible();

    await hostPage.getByRole("link", { name: "Open session" }).click();
    await expect(hostPage).toHaveURL(/\/s\/[0-9a-f-]+$/);
    await expect(hostPage.getByText("You are the host")).toBeVisible();
    await expect(
      hostPage.locator('[data-connection="live"]'),
    ).toBeVisible();

    // Mark each page so we can prove both sides received updates live rather
    // than through a reload.
    await hostPage.evaluate(() => {
      (window as unknown as { __waywiseMarker?: string }).__waywiseMarker =
        "host-page";
    });
    await guestPage.evaluate(() => {
      (window as unknown as { __waywiseMarker?: string }).__waywiseMarker =
        "guest-page";
    });

    await hostPage.getByLabel("Origin latitude").fill("12.9000");
    await hostPage.getByLabel("Origin longitude").fill("77.5900");
    await hostPage.getByLabel("Destination latitude").fill("12.9020");
    await hostPage.getByLabel("Destination longitude").fill("77.5920");
    await hostPage.getByLabel("Note (optional)").fill("Ring road detour");
    await hostPage.getByRole("button", { name: "Create proposal" }).click();
    await expect(hostPage.getByText("Proposal sent.")).toBeVisible();

    const guestPending = guestPage.locator(
      'section[aria-labelledby="pending-heading"]',
    );
    await expect(guestPending.getByText("Ring road detour")).toBeVisible();
    await expect(guestPending.getByText(/Estimate:/)).toBeVisible();
    expect(
      await guestPage.evaluate(
        () =>
          (window as unknown as { __waywiseMarker?: string }).__waywiseMarker,
      ),
    ).toBe("guest-page");

    await guestPage.getByRole("button", { name: "Accept" }).click();
    await expect(guestPage.getByText("Proposal accepted.")).toBeVisible();
    const guestAccepted = guestPage.locator(
      'section[aria-labelledby="accepted-heading"]',
    );
    await expect(guestAccepted.getByText("Ring road detour")).toBeVisible();
    await expect(
      guestPage
        .locator('section[aria-labelledby="pending-heading"]')
        .getByText("No pending proposal."),
    ).toBeVisible();

    const hostAccepted = hostPage.locator(
      'section[aria-labelledby="accepted-heading"]',
    );
    await expect(hostAccepted.getByText("Ring road detour")).toBeVisible();
    await expect(
      hostPage
        .locator('section[aria-labelledby="pending-heading"]')
        .getByText("No pending proposal."),
    ).toBeVisible();
    expect(
      await hostPage.evaluate(
        () =>
          (window as unknown as { __waywiseMarker?: string }).__waywiseMarker,
      ),
    ).toBe("host-page");

    await expect(hostPage.getByText("© OpenStreetMap contributors, ODbL")).toBeVisible();
    await expect(guestPage.getByText("© OpenStreetMap contributors, ODbL")).toBeVisible();

    expect(hostErrors).toEqual([]);
    expect(guestErrors).toEqual([]);
  } finally {
    await hostContext.close();
    await guestContext.close();
  }
});
