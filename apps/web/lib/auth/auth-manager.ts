import { apiErrorFromBody, invalidResponseError, networkError } from "@/lib/api/errors";
import {
  getJwtAuthTimeMs,
  getJwtExpiryMs,
  getJwtUserId,
} from "@/lib/auth/jwt";
import {
  clearStoredIdentity,
  clearStoredToken,
  getLocalStorage,
  readStoredToken,
  type TokenStorage,
  writeStoredToken,
} from "@/lib/auth/storage";

export const DEFAULT_REFRESH_LEAD_MS = 5 * 60 * 1000;
export const MAX_PERSISTED_AUTH_AGE_MS = 24 * 60 * 60 * 1000;

const REFRESH_ERROR_CODES_CLEARING_TOKEN = new Set([
  "auth_max_exceeded",
  "unknown_user",
  "invalid_signature",
]);

export interface AuthManagerOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
  storage?: TokenStorage | null;
  now?: () => number;
  refreshLeadMs?: number;
}

export interface AuthSnapshot {
  userId: string | null;
  hasToken: boolean;
}

interface AuthResponse {
  token: string;
  user_id: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

async function readResponseBody(response: Response): Promise<unknown> {
  let text: string;
  try {
    text = await response.text();
  } catch {
    return null;
  }
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

function parseAuthResponse(value: unknown): AuthResponse {
  if (
    isRecord(value) &&
    typeof value.token === "string" &&
    value.token.length > 0 &&
    typeof value.user_id === "string" &&
    value.user_id.length > 0
  ) {
    return { token: value.token, user_id: value.user_id };
  }
  throw invalidResponseError(200);
}

/**
 * Anonymous JWT session manager.
 *
 * The token is held in memory; localStorage is only a shared reload/restart
 * fallback, capped at 24 hours from `auth_time`. Refresh runs proactively
 * about 5 minutes before expiry and on demand once after a 401. Token values
 * are never logged.
 */
export class AuthManager {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly storage: TokenStorage | null;
  private readonly now: () => number;
  private readonly refreshLeadMs: number;
  private token: string | null = null;
  private loaded = false;
  private authInFlight: Promise<string> | null = null;
  private refreshInFlight: Promise<string> | null = null;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly listeners = new Set<() => void>();

  constructor(options: AuthManagerOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.fetchImpl =
      options.fetchImpl ??
      ((input: RequestInfo | URL, init?: RequestInit) =>
        globalThis.fetch(input, init));
    this.storage =
      options.storage === undefined ? getLocalStorage() : options.storage;
    this.now = options.now ?? (() => Date.now());
    this.refreshLeadMs = options.refreshLeadMs ?? DEFAULT_REFRESH_LEAD_MS;
  }

  /** Load a reload fallback token and arm proactive refresh. Idempotent. */
  init(): void {
    this.ensureLoaded();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getSnapshot(): AuthSnapshot {
    this.ensureLoaded();
    return {
      userId: this.token ? getJwtUserId(this.token) : null,
      hasToken: this.token !== null,
    };
  }

  getTokenSync(): string | null {
    this.ensureLoaded();
    return this.token;
  }

  getUserIdSync(): string | null {
    this.ensureLoaded();
    return this.token ? getJwtUserId(this.token) : null;
  }

  /** Return a usable token, anonymizing or refreshing when needed. */
  async getToken(): Promise<string> {
    this.ensureLoaded();
    const token = this.token;
    if (!token) {
      return this.authenticateAnonymously();
    }
    if (this.expiresWithinLead(token)) {
      return this.refreshToken();
    }
    return token;
  }

  /** Refresh regardless of the lead window; used for a single 401 retry. */
  async forceRefresh(): Promise<string> {
    this.ensureLoaded();
    return this.refreshToken();
  }

  /** Clear in-memory and persisted identity. */
  clear(): void {
    this.token = null;
    this.clearTimer();
    clearStoredToken(this.storage);
    this.notify();
  }

  /** Leave the session: clear identity and the last-session pointer. */
  leave(): void {
    this.token = null;
    this.clearTimer();
    clearStoredIdentity(this.storage);
    this.notify();
  }

  dispose(): void {
    this.clearTimer();
    this.listeners.clear();
  }

  private ensureLoaded(): void {
    if (this.loaded) return;
    this.loaded = true;
    const stored = readStoredToken(this.storage);
    if (!stored) return;
    const authTime = getJwtAuthTimeMs(stored);
    if (
      getJwtUserId(stored) === null ||
      getJwtExpiryMs(stored) === null ||
      authTime === null ||
      this.now() - authTime > MAX_PERSISTED_AUTH_AGE_MS
    ) {
      clearStoredToken(this.storage);
      return;
    }
    this.token = stored;
    this.scheduleProactiveRefresh(stored);
  }

  private notify(): void {
    for (const listener of this.listeners) {
      listener();
    }
  }

  private setToken(token: string): void {
    if (getJwtUserId(token) === null || getJwtExpiryMs(token) === null) {
      throw invalidResponseError(200);
    }
    this.token = token;
    writeStoredToken(this.storage, token);
    this.scheduleProactiveRefresh(token);
    this.notify();
  }

  private clearTimer(): void {
    if (this.refreshTimer !== null) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = null;
    }
  }

  private expiresWithinLead(token: string): boolean {
    const expiry = getJwtExpiryMs(token);
    if (expiry === null) return true;
    return expiry - this.now() <= this.refreshLeadMs;
  }

  private scheduleProactiveRefresh(token: string): void {
    this.clearTimer();
    const expiry = getJwtExpiryMs(token);
    if (expiry === null) return;
    const delay = Math.max(0, expiry - this.refreshLeadMs - this.now());
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      if (this.token !== token) return;
      if (this.expiresWithinLead(token)) {
        void this.refreshToken().catch(() => {
          // Failure is surfaced by the next request; expiry rejection clears
          // the token per the backend refresh rules.
        });
      } else {
        this.scheduleProactiveRefresh(token);
      }
    }, delay);
  }

  private async rawAuthRequest(
    path: string,
    init: RequestInit,
  ): Promise<Response> {
    try {
      return await this.fetchImpl(`${this.baseUrl}${path}`, init);
    } catch {
      throw networkError();
    }
  }

  private async readAuthResponse(response: Response): Promise<AuthResponse> {
    if (!response.ok) {
      throw apiErrorFromBody(response.status, await readResponseBody(response));
    }
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw invalidResponseError(response.status);
    }
    return parseAuthResponse(body);
  }

  private authenticateAnonymously(): Promise<string> {
    if (this.authInFlight) {
      return this.authInFlight;
    }
    this.authInFlight = (async () => {
      const response = await this.rawAuthRequest("/auth/anonymous", {
        method: "POST",
      });
      const data = await this.readAuthResponse(response);
      this.setToken(data.token);
      return data.token;
    })().finally(() => {
      this.authInFlight = null;
    });
    return this.authInFlight;
  }

  private refreshToken(): Promise<string> {
    if (this.refreshInFlight) {
      return this.refreshInFlight;
    }
    const current = this.token;
    if (!current) {
      return this.authenticateAnonymously();
    }
    this.refreshInFlight = (async () => {
      const response = await this.rawAuthRequest("/auth/refresh", {
        method: "POST",
        headers: { Authorization: `Bearer ${current}` },
      });
      if (!response.ok) {
        const error = apiErrorFromBody(
          response.status,
          await readResponseBody(response),
        );
        if (
          this.token === current &&
          (response.status === 401 ||
            REFRESH_ERROR_CODES_CLEARING_TOKEN.has(error.code))
        ) {
          this.clear();
        }
        throw error;
      }
      const data = await this.readAuthResponse(response);
      this.setToken(data.token);
      return data.token;
    })().finally(() => {
      this.refreshInFlight = null;
    });
    return this.refreshInFlight;
  }
}
