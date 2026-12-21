import type { components } from "@contracts/openapi";

export type AnonymousAuthResponse = components["schemas"]["AnonymousAuthResponse"];
export type SessionResponse = components["schemas"]["SessionResponse"];
export type InviteCreate = components["schemas"]["InviteCreate"];
export type InviteResponse = components["schemas"]["InviteResponse"];
export type InvitePublicResponse = components["schemas"]["InvitePublicResponse"];
export type InviteRevokeResponse = components["schemas"]["InviteRevokeResponse"];
export type JoinRequest = components["schemas"]["JoinRequest"];
export type ClosureCreateRequest = components["schemas"]["ClosureCreateRequest"];
export type ClosureResponse = components["schemas"]["ClosureResponse"];
export type ClosureListResponse = components["schemas"]["ClosureListResponse"];
export type ProposalCreateRequest = components["schemas"]["ProposalCreateRequest"];
export type ProposalResponse = components["schemas"]["ProposalResponse"];
export type ProposalListResponse = components["schemas"]["ProposalListResponse"];
export type ProposalCurrentResponse = components["schemas"]["ProposalCurrentResponse"];
export type AutoAcceptSettingsRequest = components["schemas"]["AutoAcceptSettingsRequest"];
export type SessionSettingsResponse = components["schemas"]["SessionSettingsResponse"];
export type Coordinate = components["schemas"]["Coordinate"];
export type RoutePreviewRequest = components["schemas"]["RoutePreviewRequest"];
export type RoutePreviewResponse = components["schemas"]["RoutePreviewResponse"];
export type SnapRequest = components["schemas"]["SnapRequest"];
export type SnapResponse = components["schemas"]["SnapResponse"];
export type GraphInfoResponse = components["schemas"]["GraphInfoResponse"];
export type GraphLimits = components["schemas"]["GraphLimits"];

/** Fields with backend defaults are optional at the call site. */
export type ProposalCreateInput = Pick<
  ProposalCreateRequest,
  "origin" | "destination"
> &
  Partial<
    Pick<
      ProposalCreateRequest,
      "via_points" | "blocked_edge_ids" | "use_closures" | "note"
    >
  >;
