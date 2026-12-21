/* eslint-disable */
/**
 * Generated from packages/contracts/schema/realtime.json.
 * Do not edit by hand. Run `npm run contracts` in apps/web.
 */

export type WaywiseRealtimeMessages =
  | SnapshotMessage
  | ClosureCreatedMessage
  | ClosureRemovedMessage
  | ProposalCreatedMessage
  | ProposalUpdatedMessage
  | SettingsUpdatedMessage
  | AuthMessage
  | PingMessage
  | PongMessage
  | ErrorMessage
  | GuestPositionMessage
  | GuestPositionServerMessage;
export type AutoAccepted = boolean;
export type BlockedEdgeIds = string[];
export type CreatedAt = string;
export type CreatedBy = string;
export type DecidedAt = string | null;
export type DecidedBy = string | null;
export type Lat = number;
export type Lon = number;
export type ExpiresAt = string;
export type GraphSha = string;
export type Id = string;
export type Note = string;
export type DistanceM = number;
export type DurationS = number;
export type EdgeIds = string[];
export type Polyline6 = string;
export type EdgeDistanceM = number;
export type EdgeId = string;
export type Kind = "origin" | "via" | "destination";
export type NodeDistanceM = number;
export type NodeId = number;
export type ViaIndex = number | null;
export type SnappedVia = SnappedViaResult[];
export type Seq = number;
export type SessionId = string;
export type Status = "pending" | "accepted" | "declined" | "expired" | "superseded" | "withdrawn";
export type ViaPoints = Coordinate[];
export type CreatedAt1 = string;
export type CreatedBy1 = string;
export type EdgeIds1 = string[];
export type EdgePolylines = string[];
export type ExpiresAt1 = string | null;
export type GraphSha1 = string;
export type Id1 = string;
export type Label = string;
export type RemovedAt = string | null;
export type SessionId1 = string;
export type Closures = ClosureResponse[];
export type GuestId = string | null;
export type HostId = string;
export type SessionId2 = string;
export type AutoAcceptHostProposals = boolean;
export type Status1 = string;
export type Type = "snapshot";
export type Version = number;
export type SessionId3 = string;
export type Type1 = "closure.created";
export type Version1 = number;
export type SessionId4 = string;
export type Type2 = "closure.removed";
export type Version2 = number;
export type SessionId5 = string;
export type Type3 = "proposal.created";
export type Version3 = number;
export type SessionId6 = string;
export type Type4 = "proposal.updated";
export type Version4 = number;
export type SessionId7 = string;
export type Type5 = "settings.updated";
export type Version5 = number;
export type Token = string;
export type Type6 = "auth";
export type Type7 = "ping";
export type Type8 = "pong";
export type Code = string;
export type Message = string;
export type Type9 = "error";
export type Lat1 = number;
export type Lng = number;
export type Type10 = "guest_position";
export type Version6 = number;
export type GuestId1 = string;
export type Lat2 = number;
export type Lng1 = number;
export type SessionId8 = string;
export type Type11 = "guest_position";
export type Version7 = number;

export interface SnapshotMessage {
  accepted_proposal?: ProposalResponse | null;
  closures?: Closures;
  guest_id?: GuestId;
  host_id: HostId;
  pending_proposal?: ProposalResponse | null;
  session_id: SessionId2;
  settings: SessionSettingsResponse;
  status: Status1;
  type?: Type;
  version: Version;
  [k: string]: unknown;
}
export interface ProposalResponse {
  auto_accepted: AutoAccepted;
  blocked_edge_ids: BlockedEdgeIds;
  created_at: CreatedAt;
  created_by: CreatedBy;
  decided_at: DecidedAt;
  decided_by: DecidedBy;
  destination: Coordinate;
  expires_at: ExpiresAt;
  graph_sha: GraphSha;
  id: Id;
  note: Note;
  origin: Coordinate;
  result: ProposalResult;
  seq: Seq;
  session_id: SessionId;
  status: Status;
  via_points: ViaPoints;
  [k: string]: unknown;
}
export interface Coordinate {
  lat: Lat;
  lon: Lon;
  [k: string]: unknown;
}
export interface ProposalResult {
  distance_m: DistanceM;
  duration_s: DurationS;
  edge_ids: EdgeIds;
  polyline6: Polyline6;
  snapped_via: SnappedVia;
  [k: string]: unknown;
}
export interface SnappedViaResult {
  edge_distance_m: EdgeDistanceM;
  edge_id: EdgeId;
  kind: Kind;
  node_distance_m: NodeDistanceM;
  node_id: NodeId;
  via_index: ViaIndex;
  [k: string]: unknown;
}
export interface ClosureResponse {
  created_at: CreatedAt1;
  created_by: CreatedBy1;
  edge_ids: EdgeIds1;
  edge_polylines: EdgePolylines;
  expires_at: ExpiresAt1;
  graph_sha: GraphSha1;
  id: Id1;
  label: Label;
  removed_at: RemovedAt;
  session_id: SessionId1;
  [k: string]: unknown;
}
export interface SessionSettingsResponse {
  auto_accept_host_proposals: AutoAcceptHostProposals;
  [k: string]: unknown;
}
export interface ClosureCreatedMessage {
  closure: ClosureResponse;
  session_id: SessionId3;
  type?: Type1;
  version: Version1;
  [k: string]: unknown;
}
export interface ClosureRemovedMessage {
  closure: ClosureResponse;
  session_id: SessionId4;
  type?: Type2;
  version: Version2;
  [k: string]: unknown;
}
export interface ProposalCreatedMessage {
  proposal: ProposalResponse;
  session_id: SessionId5;
  type?: Type3;
  version: Version3;
  [k: string]: unknown;
}
export interface ProposalUpdatedMessage {
  proposal: ProposalResponse;
  session_id: SessionId6;
  type?: Type4;
  version: Version4;
  [k: string]: unknown;
}
export interface SettingsUpdatedMessage {
  session_id: SessionId7;
  settings: SessionSettingsResponse;
  type?: Type5;
  version: Version5;
  [k: string]: unknown;
}
export interface AuthMessage {
  token: Token;
  type?: Type6;
  [k: string]: unknown;
}
export interface PingMessage {
  type?: Type7;
  [k: string]: unknown;
}
export interface PongMessage {
  type?: Type8;
  [k: string]: unknown;
}
export interface ErrorMessage {
  code: Code;
  message: Message;
  type?: Type9;
  [k: string]: unknown;
}
/**
 * Client -> server guest position update.
 */
export interface GuestPositionMessage {
  lat: Lat1;
  lng: Lng;
  type?: Type10;
  version: Version6;
  [k: string]: unknown;
}
/**
 * Server -> client fan-out of a guest position update.
 */
export interface GuestPositionServerMessage {
  guest_id: GuestId1;
  lat: Lat2;
  lng: Lng1;
  session_id: SessionId8;
  type?: Type11;
  version: Version7;
  [k: string]: unknown;
}
