import type { ApiClient } from "@/lib/api/client";
import type { AuthManager } from "@/lib/auth/auth-manager";
import { getWsBaseUrl } from "@/lib/config";

import { parseRealtimeMessage } from "./messages";
import {
  initialRealtimeState,
  reduceRealtime,
  type RealtimeState,
} from "./reducer";

export type ConnectionStatus =
  | "connecting"
  | "live"
  | "reconnecting"
  | "failed";

export interface RealtimeUpdate {
  state: RealtimeState;
  connection: ConnectionStatus;
  error: string | null;
}

export interface SessionRealtimeConnectionOptions {
  sessionId: string;
  auth: AuthManager;
  api: ApiClient;
  onUpdate: (update: RealtimeUpdate) => void;
  wsUrl?: string;
  createWebSocket?: (url: string) => WebSocket;
  now?: () => number;
  random?: () => number;
}

const OPEN = 1;
const HEARTBEAT_INTERVAL_MS = 25_000;
const HEARTBEAT_TIMEOUT_MS = 75_000;
const RECONNECT_BASE_MS = 500;
const RECONNECT_MAX_MS = 15_000;

/**
 * WebSocket client for one session.
 *
 * Follows docs/realtime.md: first frame is `{type:"auth"}`; the server then
 * sends a snapshot; state events are versioned. On disconnect, version gaps,
 * or reconnect it resyncs via REST (`/proposals/current` and `/closures`) and
 * reconnects with exponential backoff plus jitter. Data is only marked live
 * after a fresh snapshot arrives.
 */
export class SessionRealtimeConnection {
  private readonly sessionId: string;
  private readonly auth: AuthManager;
  private readonly api: ApiClient;
  private readonly onUpdate: (update: RealtimeUpdate) => void;
  private readonly wsUrl?: string;
  private readonly createWebSocket: (url: string) => WebSocket;
  private readonly now: () => number;
  private readonly random: () => number;

  private state: RealtimeState = initialRealtimeState;
  private connection: ConnectionStatus = "connecting";
  private error: string | null = null;
  private ws: WebSocket | null = null;
  private stopped = false;
  private fatal = false;
  private hasConnected = false;
  private connectRequestId = 0;
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private lastMessageAt = 0;
  private resyncPromise: Promise<void> | null = null;

  constructor(options: SessionRealtimeConnectionOptions) {
    this.sessionId = options.sessionId;
    this.auth = options.auth;
    this.api = options.api;
    this.onUpdate = options.onUpdate;
    this.wsUrl = options.wsUrl;
    this.createWebSocket =
      options.createWebSocket ??
      ((url: string) => new WebSocket(url) as WebSocket);
    this.now = options.now ?? (() => Date.now());
    this.random = options.random ?? (() => Math.random());
  }

  start(): void {
    this.stopped = false;
    this.fatal = false;
    void this.openSocket();
  }

  stop(): void {
    this.stopped = true;
    this.connectRequestId += 1;
    this.clearReconnectTimer();
    this.stopHeartbeat();
    this.closeCurrentSocket();
  }

  /** Refetch /sessions/{id}, /closures and /proposals/current for resync. */
  resyncFromRest(): Promise<void> {
    if (this.resyncPromise) return this.resyncPromise;
    this.resyncPromise = this.performRestResync().finally(() => {
      this.resyncPromise = null;
    });
    return this.resyncPromise;
  }

  private emit(): void {
    this.onUpdate({
      state: this.state,
      connection: this.connection,
      error: this.error,
    });
  }

  private setConnection(connection: ConnectionStatus): void {
    this.connection = connection;
    this.emit();
  }

  private setError(error: string | null): void {
    this.error = error;
    this.emit();
  }

  private buildSocketUrl(): string {
    const base =
      this.wsUrl ??
      `${getWsBaseUrl()}/ws/sessions/${encodeURIComponent(this.sessionId)}`;
    return base.replace(/\/+$/, "");
  }

  private async openSocket(): Promise<void> {
    if (this.stopped || this.fatal) return;
    const requestId = ++this.connectRequestId;

    this.setConnection(this.hasConnected ? "reconnecting" : "connecting");

    let token: string;
    try {
      token = await this.auth.getToken();
    } catch {
      if (requestId !== this.connectRequestId || this.stopped) return;
      this.requestReconnect("Could not authenticate for live updates.");
      return;
    }
    if (requestId !== this.connectRequestId || this.stopped) return;

    let url: string;
    try {
      url = this.buildSocketUrl();
    } catch {
      this.fatal = true;
      this.error = "The app is not configured to reach the server.";
      this.setConnection("failed");
      return;
    }

    let ws: WebSocket;
    try {
      ws = this.createWebSocket(url);
    } catch {
      this.requestReconnect("Could not open the live connection.");
      return;
    }

    this.ws = ws;
    this.lastMessageAt = this.now();

    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.lastMessageAt = this.now();
      this.sendJson(ws, { type: "auth", token });
      this.startHeartbeat(ws);
    };
    ws.onmessage = (event) => {
      if (this.ws !== ws) return;
      this.lastMessageAt = this.now();
      this.handleIncoming(event.data);
    };
    ws.onerror = () => {
      // The close event that follows decides whether to reconnect.
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.stopHeartbeat();
      if (this.stopped || this.fatal) return;
      this.requestReconnect(null);
      void this.resyncFromRest();
    };
  }

  private handleIncoming(raw: unknown): void {
    const parsed = parseRealtimeMessage(raw);
    if (!parsed || parsed.type === "other") return;

    switch (parsed.type) {
      case "ping":
        this.sendRaw({ type: "ping" });
        return;
      case "pong":
        return;
      case "error":
        this.handleServerError(parsed.code, parsed.message);
        return;
      case "snapshot": {
        const next = reduceRealtime(this.state, {
          type: "snapshot",
          message: parsed.snapshot,
        });
        const wasReconnect = this.hasConnected;
        this.state = next;
        this.hasConnected = true;
        this.reconnectAttempt = 0;
        this.error = null;
        this.setConnection("live");
        if (wasReconnect) {
          void this.resyncFromRest();
        }
        return;
      }
      case "event": {
        const previous = this.state;
        const next = reduceRealtime(previous, {
          type: "event",
          message: parsed.event,
        });
        this.state = next;
        if (next.resyncRequired && !previous.resyncRequired) {
          this.handleVersionGap();
        } else {
          this.emit();
        }
        return;
      }
    }
  }

  private handleServerError(code: string, message: string): void {
    if (code === "forbidden" || code === "session_not_found") {
      this.fatal = true;
      this.error = message;
      this.setConnection("failed");
      this.closeCurrentSocket();
      return;
    }
    if (code === "invalid_token" || code === "unknown_user") {
      this.error = message;
      this.setConnection("reconnecting");
      void this.auth
        .forceRefresh()
        .catch(() => undefined)
        .finally(() => {
          if (!this.stopped && !this.fatal) {
            this.closeCurrentSocket();
            this.requestReconnect(null);
          }
        });
      return;
    }
    this.setError(message);
  }

  private handleVersionGap(): void {
    this.error = "Live updates arrived out of order; resynchronizing.";
    this.setConnection("reconnecting");
    void this.resyncFromRest();
    this.closeCurrentSocket();
    this.clearReconnectTimer();
    this.reconnectAttempt = 0;
    void this.openSocket();
  }

  private requestReconnect(error: string | null): void {
    if (error !== null) {
      this.error = error;
    }
    this.setConnection(this.hasConnected ? "reconnecting" : "connecting");
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.fatal || this.reconnectTimer !== null) return;
    const base = Math.min(
      RECONNECT_MAX_MS,
      RECONNECT_BASE_MS * 2 ** this.reconnectAttempt,
    );
    const jitter = Math.floor(this.random() * 250);
    const delay = base + jitter;
    this.reconnectAttempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.openSocket();
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private startHeartbeat(ws: WebSocket): void {
    this.stopHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      if (this.ws !== ws || this.stopped) return;
      if (this.now() - this.lastMessageAt > HEARTBEAT_TIMEOUT_MS) {
        this.closeCurrentSocket();
        this.requestReconnect("The live connection timed out.");
        return;
      }
      this.sendJson(ws, { type: "ping" });
    }, HEARTBEAT_INTERVAL_MS);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private closeCurrentSocket(): void {
    this.stopHeartbeat();
    const ws = this.ws;
    if (!ws) return;
    this.ws = null;
    ws.onopen = null;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
    try {
      ws.close();
    } catch {
      // Closing an already-closed socket is harmless.
    }
  }

  private sendJson(ws: WebSocket, payload: unknown): void {
    if (ws.readyState !== OPEN) return;
    try {
      ws.send(JSON.stringify(payload));
    } catch {
      // The close handler will schedule a reconnect.
    }
  }

  private sendRaw(payload: unknown): void {
    const ws = this.ws;
    if (!ws) return;
    this.sendJson(ws, payload);
  }

  private async performRestResync(): Promise<void> {
    if (this.stopped) return;
    if (!this.state.snapshot) return;
    try {
      const [session, closures, current] = await Promise.all([
        this.api.getSession(this.sessionId),
        this.api.listClosures(this.sessionId),
        this.api.getCurrentProposals(this.sessionId),
      ]);
      if (this.stopped) return;
      const next = reduceRealtime(this.state, {
        type: "resync",
        version: session.version,
        status: session.status,
        hostId: session.host_id,
        guestId: session.guest_id,
        closures: closures.closures,
        pendingProposal: current.pending,
        acceptedProposal: current.accepted,
      });
      this.state = next;
      this.emit();
    } catch {
      // Keep the current (non-live) state; the socket reconnect supplies a
      // fresh snapshot when available.
    }
  }
}
