import {
  apiErrorFromResponse,
  invalidResponseError,
  networkError,
} from "@/lib/api/errors";
import type {
  AutoAcceptSettingsRequest,
  ClosureCreateRequest,
  ClosureListResponse,
  ClosureResponse,
  Coordinate,
  GraphInfoResponse,
  InviteCreate,
  InvitePublicResponse,
  InviteResponse,
  InviteRevokeResponse,
  ProposalCreateInput,
  ProposalCreateRequest,
  ProposalCurrentResponse,
  ProposalListResponse,
  ProposalResponse,
  RoutePreviewRequest,
  RoutePreviewResponse,
  SessionResponse,
  SessionSettingsResponse,
  SnapRequest,
  SnapResponse,
} from "@/lib/api/types";
import type { AuthManager } from "@/lib/auth/auth-manager";

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

/**
 * Typed HTTP client over the generated OpenAPI contracts.
 *
 * All failures become ApiError. Authenticated requests obtain a token from
 * AuthManager and retry exactly once after a 401 by refreshing the token.
 */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(
    private readonly auth: AuthManager,
    options: { baseUrl: string; fetchImpl?: typeof fetch },
  ) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.fetchImpl =
      options.fetchImpl ??
      ((input: RequestInfo | URL, init?: RequestInit) =>
        globalThis.fetch(input, init));
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const token = await this.auth.getToken();
    let response = await this.rawFetch(path, options, token);
    if (response.status === 401) {
      const refreshed = await this.auth.forceRefresh();
      response = await this.rawFetch(path, options, refreshed);
    }
    return this.parseResponse<T>(response);
  }

  async publicRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const response = await this.rawFetch(path, options, null);
    return this.parseResponse<T>(response);
  }

  private async rawFetch(
    path: string,
    options: RequestOptions,
    token: string | null,
  ): Promise<Response> {
    const headers = new Headers(options.headers);
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    let body: string | undefined;
    if (options.body !== undefined) {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(options.body);
    }
    try {
      return await this.fetchImpl(`${this.baseUrl}${path}`, {
        method: options.method ?? "GET",
        headers,
        body,
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        throw error;
      }
      throw networkError();
    }
  }

  private async parseResponse<T>(response: Response): Promise<T> {
    if (!response.ok) {
      throw await apiErrorFromResponse(response);
    }
    if (response.status === 204) {
      return undefined as T;
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw invalidResponseError(response.status);
    }
  }

  // Auth endpoints are handled by AuthManager directly.

  createSession(): Promise<SessionResponse> {
    return this.request<SessionResponse>("/sessions", { method: "POST" });
  }

  getSession(sessionId: string): Promise<SessionResponse> {
    return this.request<SessionResponse>(
      `/sessions/${encodeURIComponent(sessionId)}`,
    );
  }

  endSession(sessionId: string): Promise<SessionResponse> {
    return this.request<SessionResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/end`,
      { method: "POST" },
    );
  }

  revokeSession(sessionId: string): Promise<SessionResponse> {
    return this.request<SessionResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/revoke`,
      { method: "POST" },
    );
  }

  createInvite(
    sessionId: string,
    payload: InviteCreate = {},
  ): Promise<InviteResponse> {
    return this.request<InviteResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/invites`,
      { method: "POST", body: payload },
    );
  }

  revokeInvite(inviteId: string): Promise<InviteRevokeResponse> {
    return this.request<InviteRevokeResponse>(
      `/invites/${encodeURIComponent(inviteId)}/revoke`,
      { method: "POST" },
    );
  }

  getInvitePublic(token: string): Promise<InvitePublicResponse> {
    return this.publicRequest<InvitePublicResponse>(
      `/invites/${encodeURIComponent(token)}/public`,
    );
  }

  joinSession(sessionId: string, inviteToken: string): Promise<SessionResponse> {
    return this.request<SessionResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/join`,
      { method: "POST", body: { invite_token: inviteToken } },
    );
  }

  listClosures(sessionId: string): Promise<ClosureListResponse> {
    return this.request<ClosureListResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/closures`,
    );
  }

  createClosure(
    sessionId: string,
    payload: ClosureCreateRequest,
  ): Promise<ClosureResponse> {
    return this.request<ClosureResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/closures`,
      { method: "POST", body: payload },
    );
  }

  deleteClosure(sessionId: string, closureId: string): Promise<ClosureResponse> {
    return this.request<ClosureResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/closures/${encodeURIComponent(closureId)}`,
      { method: "DELETE" },
    );
  }

  createProposal(
    sessionId: string,
    input: ProposalCreateInput,
  ): Promise<ProposalResponse> {
    const payload: ProposalCreateRequest = {
      origin: input.origin,
      destination: input.destination,
      via_points: input.via_points ?? [],
      blocked_edge_ids: input.blocked_edge_ids ?? [],
      use_closures: input.use_closures ?? true,
      note: input.note ?? "",
    };
    return this.request<ProposalResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals`,
      { method: "POST", body: payload },
    );
  }

  listProposals(sessionId: string): Promise<ProposalListResponse> {
    return this.request<ProposalListResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals`,
    );
  }

  getCurrentProposals(sessionId: string): Promise<ProposalCurrentResponse> {
    return this.request<ProposalCurrentResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals/current`,
    );
  }

  acceptProposal(sessionId: string, proposalId: string): Promise<ProposalResponse> {
    return this.request<ProposalResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals/${encodeURIComponent(proposalId)}/accept`,
      { method: "POST" },
    );
  }

  declineProposal(sessionId: string, proposalId: string): Promise<ProposalResponse> {
    return this.request<ProposalResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals/${encodeURIComponent(proposalId)}/decline`,
      { method: "POST" },
    );
  }

  withdrawProposal(sessionId: string, proposalId: string): Promise<ProposalResponse> {
    return this.request<ProposalResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/proposals/${encodeURIComponent(proposalId)}/withdraw`,
      { method: "POST" },
    );
  }

  updateAutoAccept(
    sessionId: string,
    autoAcceptHostProposals: boolean,
  ): Promise<SessionSettingsResponse> {
    const payload: AutoAcceptSettingsRequest = {
      auto_accept_host_proposals: autoAcceptHostProposals,
    };
    return this.request<SessionSettingsResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/settings/auto-accept`,
      { method: "PUT", body: payload },
    );
  }

  previewRoute(
    sessionId: string,
    payload: RoutePreviewRequest,
    options: { signal?: AbortSignal } = {},
  ): Promise<RoutePreviewResponse> {
    return this.request<RoutePreviewResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/route/preview`,
      { method: "POST", body: payload, signal: options.signal },
    );
  }

  snap(
    sessionId: string,
    payload: SnapRequest,
    options: { signal?: AbortSignal } = {},
  ): Promise<SnapResponse> {
    return this.request<SnapResponse>(
      `/sessions/${encodeURIComponent(sessionId)}/snap`,
      { method: "POST", body: payload, signal: options.signal },
    );
  }

  getGraphInfo(): Promise<GraphInfoResponse> {
    return this.publicRequest<GraphInfoResponse>("/graph/info");
  }
}

export type { Coordinate };
