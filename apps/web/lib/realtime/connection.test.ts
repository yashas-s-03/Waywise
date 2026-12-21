import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "@/lib/api/client";
import type { AuthManager } from "@/lib/auth/auth-manager";
import { makeClosure, makeProposal, makeSnapshot } from "@/test/helpers";

import {
  SessionRealtimeConnection,
  type RealtimeUpdate,
} from "./connection";

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.readyState = 3;
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }

  receive(payload: unknown): void {
    this.onmessage?.({
      data: typeof payload === "string" ? payload : JSON.stringify(payload),
    } as MessageEvent);
  }

  serverClose(): void {
    this.readyState = 3;
    this.onclose?.(new Event("close") as CloseEvent);
  }

  parsedSent(): unknown[] {
    return this.sent.map((item) => JSON.parse(item) as unknown);
  }
}

function makeApi() {
  const getSession = vi.fn().mockResolvedValue({
    id: "session-1",
    host_id: "host-1",
    guest_id: "guest-1",
    status: "active",
    version: 6,
  });
  const listClosures = vi
    .fn()
    .mockResolvedValue({ closures: [makeClosure({ id: "closure-1" })] });
  const getCurrentProposals = vi.fn().mockResolvedValue({
    pending: makeProposal({ id: "proposal-1" }),
    accepted: null,
  });
  return {
    api: {
      getSession,
      listClosures,
      getCurrentProposals,
    } as unknown as ApiClient,
    getSession,
    listClosures,
    getCurrentProposals,
  };
}

function setup(options: { random?: () => number } = {}) {
  FakeWebSocket.instances = [];
  const updates: RealtimeUpdate[] = [];
  const auth = {
    getToken: vi.fn().mockResolvedValue("token-1"),
    forceRefresh: vi.fn().mockResolvedValue("token-2"),
  } as unknown as AuthManager;
  const { api, getSession, listClosures, getCurrentProposals } = makeApi();
  const connection = new SessionRealtimeConnection({
    sessionId: "session-1",
    auth,
    api,
    onUpdate: (update) => updates.push(update),
    wsUrl: "ws://api.test/ws/sessions/session-1",
    createWebSocket: (url) => new FakeWebSocket(url) as unknown as WebSocket,
    random: options.random ?? (() => 0),
  });
  return {
    connection,
    updates,
    auth,
    getSession,
    listClosures,
    getCurrentProposals,
  };
}

async function flush(): Promise<void> {
  await vi.advanceTimersByTimeAsync(0);
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("SessionRealtimeConnection", () => {
  it("authenticates in the first message and becomes live on snapshot", async () => {
    const { connection, updates, auth } = setup();

    connection.start();
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    expect(auth.getToken).toHaveBeenCalledTimes(1);
    expect(ws.url).toBe("ws://api.test/ws/sessions/session-1");
    expect(updates.at(-1)?.connection).toBe("connecting");

    ws.open();
    expect(ws.parsedSent()[0]).toEqual({ type: "auth", token: "token-1" });

    ws.receive(makeSnapshot({ version: 3 }));
    expect(updates.at(-1)?.connection).toBe("live");
    expect(updates.at(-1)?.state.version).toBe(3);
    expect(updates.at(-1)?.error).toBeNull();

    ws.receive({ type: "ping" });
    expect(ws.parsedSent()).toContainEqual({ type: "ping" });

    connection.stop();
  });

  it("resyncs via REST and reconnects after a version gap", async () => {
    const {
      connection,
      updates,
      getSession,
      listClosures,
      getCurrentProposals,
    } = setup();

    connection.start();
    await flush();
    const first = FakeWebSocket.instances[0];
    first.open();
    first.receive(makeSnapshot({ version: 2 }));
    expect(updates.at(-1)?.connection).toBe("live");

    first.receive({
      type: "settings.updated",
      session_id: "session-1",
      version: 6,
      settings: { auto_accept_host_proposals: true },
    });
    await flush();

    expect(
      updates.some(
        (update) =>
          update.connection === "reconnecting" &&
          update.state.resyncRequired === true,
      ),
    ).toBe(true);
    expect(getSession).toHaveBeenCalledWith("session-1");
    expect(listClosures).toHaveBeenCalledWith("session-1");
    expect(getCurrentProposals).toHaveBeenCalledWith("session-1");

    const latest = updates.at(-1);
    expect(latest?.state.resyncRequired).toBe(false);
    expect(latest?.state.version).toBe(6);
    expect(latest?.state.snapshot?.closures[0]?.id).toBe("closure-1");
    expect(latest?.state.snapshot?.pendingProposal?.id).toBe("proposal-1");
    expect(latest?.connection).toBe("reconnecting");

    expect(FakeWebSocket.instances).toHaveLength(2);
    const second = FakeWebSocket.instances[1];
    second.open();
    expect(second.parsedSent()[0]).toEqual({ type: "auth", token: "token-1" });
    second.receive(
      makeSnapshot({
        version: 6,
        closures: [makeClosure({ id: "closure-1" })],
        pending_proposal: makeProposal({ id: "proposal-1" }),
      }),
    );
    expect(updates.at(-1)?.connection).toBe("live");
    expect(updates.at(-1)?.state.version).toBe(6);

    connection.stop();
  });

  it("reconnects with exponential backoff plus jitter after a close", async () => {
    const { connection, updates } = setup({ random: () => 0.5 });

    connection.start();
    await flush();
    const first = FakeWebSocket.instances[0];
    first.open();
    first.receive(makeSnapshot({ version: 1 }));

    first.serverClose();
    expect(updates.at(-1)?.connection).toBe("reconnecting");

    // First retry: 500 ms base + floor(0.5 * 250) = 625 ms.
    await vi.advanceTimersByTimeAsync(624);
    expect(FakeWebSocket.instances).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(2);

    const second = FakeWebSocket.instances[1];
    // Close before a snapshot arrives so the backoff attempt counter keeps
    // escalating instead of resetting on a successful live snapshot.
    second.serverClose();
    // Second retry: 1000 ms base + 125 ms jitter = 1125 ms.
    await vi.advanceTimersByTimeAsync(1124);
    expect(FakeWebSocket.instances).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(3);

    connection.stop();
  });
});
