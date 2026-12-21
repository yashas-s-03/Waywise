/**
 * Backend error codes exposed by typed `{code, message}` responses and
 * WebSocket error messages. Kept with the generated API contracts so tests
 * can verify every code is preserved by ApiError parsing.
 */
export const BACKEND_ERROR_CODES = [
  // Auth and refresh
  "missing_token",
  "invalid_signature",
  "invalid_token",
  "missing_auth_time",
  "token_expired",
  "auth_max_exceeded",
  "unknown_user",
  // Authorization and route control
  "forbidden",
  "session_not_found",
  "session_ended",
  "proposal_not_found",
  "closure_not_found",
  "closure_limit_reached",
  "invalid_transition",
  "validation_error",
  "graph_changed",
  "routing_unavailable",
  "graph_metadata_missing",
  // Routing
  "invalid_coordinate",
  "outside_bbox",
  "off_road",
  "no_route",
  "unknown_edge",
  "route_timeout",
  "graph_format_error",
  "routing_error",
  // WebSocket control
  "auth_timeout",
  "message_too_large",
  "invalid_json",
  "not_authenticated",
  "already_authenticated",
  "unknown_message_type",
] as const;

export type BackendErrorCode = (typeof BACKEND_ERROR_CODES)[number];

export type ApiErrorCode =
  | BackendErrorCode
  | "network_error"
  | "invalid_response"
  | "unexpected_error"
  | "bad_request"
  | "unauthorized"
  | "not_found"
  | "conflict"
  | "rate_limited"
  | "service_unavailable"
  | "http_error";

export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode | string;

  constructor(status: number, code: ApiErrorCode | string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function statusFallbackCode(status: number): ApiErrorCode {
  switch (status) {
    case 400:
      return "bad_request";
    case 401:
      return "unauthorized";
    case 403:
      return "forbidden";
    case 404:
      return "not_found";
    case 409:
      return "conflict";
    case 422:
      return "validation_error";
    case 429:
      return "rate_limited";
    case 503:
      return "service_unavailable";
    default:
      return "http_error";
  }
}

function statusFallbackMessage(status: number): string {
  switch (status) {
    case 400:
      return "The request could not be completed.";
    case 401:
      return "Authentication is required.";
    case 403:
      return "You do not have permission to do that.";
    case 404:
      return "The requested resource was not found.";
    case 409:
      return "The request conflicts with the current state.";
    case 422:
      return "Please check the submitted values and try again.";
    case 429:
      return "Too many requests. Please try again later.";
    case 503:
      return "The service is temporarily unavailable.";
    default:
      return "Something went wrong. Please try again.";
  }
}

/**
 * Convert an error response body into a typed ApiError.
 *
 * Typed backend errors are `{detail: {code, message}}`. Plain-string details
 * (some legacy session/invite errors) become a status-derived code with the
 * bounded safe message. Anything else falls back to a generic safe error and
 * never echoes arbitrary response content.
 */
export function apiErrorFromBody(status: number, body: unknown): ApiError {
  const detail = isRecord(body) && "detail" in body ? body.detail : undefined;

  if (isRecord(detail)) {
    const { code, message } = detail;
    if (
      typeof code === "string" &&
      code.trim().length > 0 &&
      typeof message === "string" &&
      message.trim().length > 0
    ) {
      return new ApiError(status, code, message);
    }
  }

  if (typeof detail === "string" && detail.trim().length > 0) {
    const safeMessage = detail.trim().slice(0, 300);
    return new ApiError(status, statusFallbackCode(status), safeMessage);
  }

  if (Array.isArray(detail)) {
    return new ApiError(
      status,
      "validation_error",
      statusFallbackMessage(422),
    );
  }

  return new ApiError(
    status,
    statusFallbackCode(status),
    statusFallbackMessage(status),
  );
}

export function networkError(): ApiError {
  return new ApiError(
    0,
    "network_error",
    "Could not reach the server. Check your connection and try again.",
  );
}

export function invalidResponseError(status: number): ApiError {
  return new ApiError(
    status,
    "invalid_response",
    "The server returned an unexpected response.",
  );
}

export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    const text = await response.text();
    if (text) {
      body = JSON.parse(text) as unknown;
    }
  } catch {
    body = null;
  }
  return apiErrorFromBody(response.status, body);
}
