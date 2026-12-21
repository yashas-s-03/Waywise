import { expect, test, type Page } from "@playwright/test";

const STUB_TILE_ORIGIN = `https://127.0.0.1:${process.env.STUB_TILE_PORT ?? "3443"}`;
const ALLOWED_HOSTS = new Set(["localhost", "127.0.0.1"]);

function parseEstimate(text: string): { distanceM: number; durationS: number } {
  const match = text.match(
    /Estimate:\s*([\d.]+)\s*(km|m)\s*·\s*([\d.]+)\s*(min|s)/,
  );
  if (!match) throw new Error(`Could not parse estimate from: ${text}`);
  const distance = Number(match[1]) * (match[2] === "km" ? 1000 : 1);
  const duration = Number(match[3]) * (match[4] === "min" ? 60 : 1);
  return { distanceM: distance, durationS: duration };
}

interface NetworkLog {
  requests: string[];
  pngRequests: string[];
  tileResponses: number[];
  unexpectedRequests: string[];
}

function watchNetwork(page: Page): NetworkLog {
  const log: NetworkLog = {
    requests: [],
    pngRequests: [],
    tileResponses: [],
    unexpectedRequests: [],
  };
  page.on("request", (request) => {
    const raw = request.url();
    if (raw.startsWith("data:") || raw.startsWith("blob:")) return;
    const url = new URL(raw);
    log.requests.push(raw);
    if (!ALLOWED_HOSTS.has(url.hostname)) {
      log.unexpectedRequests.push(raw);
    }
    if (url.pathname.endsWith(".png")) {
      log.pngRequests.push(raw);
    }
  });
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (
      url.origin === STUB_TILE_ORIGIN &&
      url.pathname.endsWith(".png")
    ) {
      log.tileResponses.push(response.status());
    }
  });
  return log;
}

test("host edits the map, blocks a fixture edge, previews the detour and sends; guest accepts", async ({
  browser,
}) => {
  const hostContext = await browser.newContext({
    baseURL: "http://localhost:3000",
    ignoreHTTPSErrors: true,
  });
  const guestContext = await browser.newContext({
    baseURL: "http://localhost:3000",
    ignoreHTTPSErrors: true,
  });
  const hostPage = await hostContext.newPage();
  const guestPage = await guestContext.newPage();

  const hostErrors: string[] = [];
  const guestErrors: string[] = [];
  const cspErrors: string[] = [];
  hostPage.on("pageerror", (error) => hostErrors.push(String(error)));
  guestPage.on("pageerror", (error) => guestErrors.push(String(error)));
  for (const page of [hostPage, guestPage]) {
    page.on("console", (message) => {
      if (
        message.type() === "error" &&
        /Content Security Policy|Refused to|ERR_/i.test(message.text())
      ) {
        cspErrors.push(message.text());
      }
    });
  }
  const hostNetwork = watchNetwork(hostPage);
  const guestNetwork = watchNetwork(guestPage);

  try {
    // Host creates a session; guest joins and the host opens the live session.
    await hostPage.goto("/host/new");
    await hostPage.getByRole("button", { name: "Create session" }).click();
    const inviteUrl = await hostPage.getByLabel("Invite link").inputValue();

    await guestPage.goto(inviteUrl);
    await guestPage.getByRole("button", { name: "Join session" }).click();
    await expect(guestPage).toHaveURL(/\/s\/[0-9a-f-]+$/);
    await expect(
      guestPage.locator('[data-connection="live"]'),
    ).toBeVisible();

    await hostPage.getByRole("link", { name: "Open session" }).click();
    await expect(hostPage).toHaveURL(/\/s\/[0-9a-f-]+$/);
    await expect(hostPage.locator('[data-connection="live"]')).toBeVisible();

    // The host map is rendered by real MapLibre in Chromium, fed only by the
    // local blank-PNG stub. Wait for the canvas and at least one tile fetch.
    const hostMap = hostPage.getByTestId("host-map");
    await expect(hostMap).toBeVisible();
    await expect(hostMap.locator("canvas.maplibregl-canvas")).toBeVisible();
    await expect
      .poll(() => hostNetwork.tileResponses.length, { timeout: 15_000 })
      .toBeGreaterThan(0);
    expect(
      hostNetwork.pngRequests.every((url) => url.startsWith(STUB_TILE_ORIGIN)),
    ).toBe(true);
    expect(hostNetwork.tileResponses.every((status) => status === 200)).toBe(
      true,
    );

    // Host sets origin/destination through the keyboard-accessible coordinate
    // disclosure on the fixture graph's central vertical edge.
    await hostPage.getByLabel("Origin latitude").fill("12.9030");
    await hostPage.getByLabel("Origin longitude").fill("77.5940");
    await hostPage.getByLabel("Destination latitude").fill("12.9040");
    await hostPage.getByLabel("Destination longitude").fill("77.5940");

    const routeState = hostPage.getByTestId("map-route-state");
    const previewText = hostPage.getByText(/Preview route\s*·\s*Estimate:/);
    await expect(previewText).toBeVisible();
    await expect(routeState).toHaveAttribute(
      "data-preview-status",
      "success",
    );
    const initialEdges =
      (await routeState.getAttribute("data-preview-edge-ids")) ?? "";
    expect(initialEdges.length).toBeGreaterThan(0);
    const initialEstimate = parseEstimate(await previewText.innerText());

    // Block the centre edge by clicking the middle of the map. With symmetric
    // fitBounds padding, the canvas centre is the bbox centre (12.9035,
    // 77.5940), the midpoint of the fixture edge between those two nodes.
    await hostPage.getByRole("button", { name: "Block road" }).click();
    await expect(
      hostPage.getByRole("button", { name: "Block road" }),
    ).toHaveAttribute("aria-pressed", "true");
    await hostMap.scrollIntoViewIfNeeded();
    const mapBox = await hostMap.boundingBox();
    if (!mapBox) throw new Error("Host map has no bounding box");
    await hostPage.mouse.click(
      mapBox.x + mapBox.width / 2,
      mapBox.y + mapBox.height / 2,
    );

    const pendingClosure = hostPage.getByTestId("pending-closure");
    await expect(pendingClosure).toBeVisible();
    await expect(
      pendingClosure.getByText(/Snap distance: \d+ m/),
    ).toBeVisible();
    // The centre of the map is on the road, so no far-snap warning appears.
    await expect(pendingClosure.getByRole("alert")).toHaveCount(0);
    await pendingClosure
      .getByLabel("Closure label (optional)")
      .fill("Blocked centre road");
    await pendingClosure.getByLabel("Closure expiry").selectOption("none");
    await pendingClosure.getByRole("button", { name: "Add closure" }).click();
    await expect(hostPage.getByText("Road closure added.")).toBeVisible();
    await expect(routeState).toHaveAttribute("data-closure-count", "1");
    await expect(hostPage.getByText("Blocked centre road")).toBeVisible();

    // The route preview recomputes around the closure: new edges and a longer
    // estimate than the direct edge.
    await expect
      .poll(
        async () => {
          const status =
            await routeState.getAttribute("data-preview-status");
          const edges = await routeState.getAttribute(
            "data-preview-edge-ids",
          );
          return status === "success" && edges && edges !== initialEdges
            ? edges
            : null;
        },
        { timeout: 15_000 },
      )
      .not.toBeNull();
    const detourEdges =
      (await routeState.getAttribute("data-preview-edge-ids")) ?? "";
    expect(detourEdges).not.toBe(initialEdges);
    const detourText = await hostPage
      .getByText(/Preview route\s*·\s*Estimate:/)
      .innerText();
    const detourEstimate = parseEstimate(detourText);
    expect(detourEstimate.distanceM).toBeGreaterThan(
      initialEstimate.distanceM,
    );

    // Host sends the server-computed proposal; guest sees it live and accepts.
    await hostPage
      .getByLabel("Note (optional)")
      .fill("Blocked centre road detour");
    await hostPage.getByRole("button", { name: "Send to guest" }).click();
    await expect(hostPage.getByText("Proposal sent.")).toBeVisible();
    await expect(
      hostPage.getByText(/Pending proposal\s*·\s*Estimate:/),
    ).toBeVisible();

    const guestPending = guestPage.locator(
      'section[aria-labelledby="pending-heading"]',
    );
    await expect(
      guestPending.getByText("Blocked centre road detour"),
    ).toBeVisible();
    await expect(guestPending.getByText(/Estimate:/)).toBeVisible();
    await guestPage.getByRole("button", { name: "Accept" }).click();
    await expect(guestPage.getByText("Proposal accepted.")).toBeVisible();

    // Host sees the accepted route distinctly, with the same edges the server
    // computed for the detour preview.
    const hostAccepted = hostPage.locator(
      'section[aria-labelledby="accepted-heading"]',
    );
    await expect(
      hostAccepted.getByText("Blocked centre road detour"),
    ).toBeVisible();
    const acceptedLegend = hostPage.getByTestId("accepted-route-legend");
    await expect(acceptedLegend).toBeVisible();
    await expect(
      acceptedLegend.getByText("Current agreed route"),
    ).toBeVisible();
    await expect
      .poll(() => routeState.getAttribute("data-accepted-edge-ids"))
      .toBe(detourEdges);
    await expect(
      hostPage.getByText(/Pending proposal\s*·\s*Estimate:/),
    ).toHaveCount(0);

    // Network boundary: only local origins; every PNG tile came from the
    // local stub, never from tile.openstreetmap.org or another provider.
    for (const log of [hostNetwork, guestNetwork]) {
      expect(log.unexpectedRequests).toEqual([]);
      for (const url of log.pngRequests) {
        expect(url.startsWith(`${STUB_TILE_ORIGIN}/`)).toBe(true);
      }
      expect(
        log.requests.some((url) => /openstreetmap/i.test(url)),
      ).toBe(false);
    }
    expect(hostNetwork.pngRequests.length).toBeGreaterThan(0);
    expect(hostNetwork.tileResponses.length).toBeGreaterThan(0);
    expect(cspErrors).toEqual([]);
    expect(hostErrors).toEqual([]);
    expect(guestErrors).toEqual([]);
  } finally {
    await hostContext.close();
    await guestContext.close();
  }
});
