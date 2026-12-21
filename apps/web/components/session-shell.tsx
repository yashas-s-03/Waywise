"use client";

import { useMemo, useState, type FormEvent } from "react";

import type { Coordinate } from "@/lib/api/types";
import { userErrorMessage } from "@/lib/errors";
import { formatEstimate, formatExpiry } from "@/lib/format";
import type { ConnectionStatus } from "@/lib/realtime/connection";
import type { RealtimeState } from "@/lib/realtime/reducer";

import { ConnectionBanner } from "./connection-banner";

export type SessionRole = "host" | "guest";

export interface ProposalFormInput {
  origin: Coordinate;
  destination: Coordinate;
  note: string;
}

export interface SessionActionHandlers {
  acceptProposal: (proposalId: string) => Promise<void>;
  declineProposal: (proposalId: string) => Promise<void>;
  setAutoAccept: (enabled: boolean) => Promise<void>;
  createProposal: (input: ProposalFormInput) => Promise<void>;
  leaveSession: () => void;
}

export interface SessionShellProps {
  sessionId: string;
  role: SessionRole;
  state: RealtimeState;
  connection: ConnectionStatus;
  connectionError: string | null;
  handlers: SessionActionHandlers;
}

type ActionKey = "accept" | "decline" | "auto" | "proposal";

function formatCoordinate(point: Coordinate): string {
  return `${point.lat.toFixed(4)}, ${point.lon.toFixed(4)}`;
}

function parseNumberStrict(raw: string): number | null {
  if (raw.trim() === "") return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

export function SessionShell({
  sessionId,
  role,
  state,
  connection,
  connectionError,
  handlers,
}: SessionShellProps) {
  const snapshot = state.snapshot;
  const isLive = connection === "live" && !state.resyncRequired;

  const [busy, setBusy] = useState<ActionKey | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [autoPending, setAutoPending] = useState<boolean | null>(null);

  const [originLat, setOriginLat] = useState("");
  const [originLon, setOriginLon] = useState("");
  const [destLat, setDestLat] = useState("");
  const [destLon, setDestLon] = useState("");
  const [note, setNote] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const handlersLocked = busy !== null || !isLive;
  const settings = snapshot?.settings;
  const autoAcceptValue =
    autoPending ?? settings?.auto_accept_host_proposals ?? false;

  const pendingProposal = snapshot?.pendingProposal ?? null;
  const acceptedProposal = snapshot?.acceptedProposal ?? null;
  const declinedProposal = snapshot?.declinedProposal ?? null;
  const closures = snapshot?.closures ?? [];

  const meta = useMemo(
    () => ({
      roleLabel: role === "host" ? "Host" : "Guest",
      status: snapshot?.status ?? "unknown",
    }),
    [role, snapshot?.status],
  );

  async function handleDecision(
    decision: "accept" | "decline",
    proposalId: string,
  ): Promise<void> {
    setBusy(decision);
    setActionError(null);
    setNotice(null);
    try {
      if (decision === "accept") {
        await handlers.acceptProposal(proposalId);
        setNotice("Proposal accepted.");
      } else {
        await handlers.declineProposal(proposalId);
        setNotice("Proposal declined.");
      }
    } catch (error) {
      setActionError(userErrorMessage(error));
    } finally {
      setBusy(null);
    }
  }

  async function handleAutoAccept(enabled: boolean): Promise<void> {
    setAutoPending(enabled);
    setBusy("auto");
    setActionError(null);
    setNotice(null);
    try {
      await handlers.setAutoAccept(enabled);
      setNotice(
        enabled ? "Auto-accept turned on." : "Auto-accept turned off.",
      );
    } catch (error) {
      setActionError(userErrorMessage(error));
    } finally {
      setAutoPending(null);
      setBusy(null);
    }
  }

  async function handleCreateProposal(
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> {
    event.preventDefault();
    setFormError(null);
    setActionError(null);
    setNotice(null);

    const latOrigin = parseNumberStrict(originLat);
    const lonOrigin = parseNumberStrict(originLon);
    const latDest = parseNumberStrict(destLat);
    const lonDest = parseNumberStrict(destLon);

    if (latOrigin === null || latOrigin < -90 || latOrigin > 90) {
      setFormError("Enter an origin latitude between -90 and 90.");
      return;
    }
    if (lonOrigin === null || lonOrigin < -180 || lonOrigin > 180) {
      setFormError("Enter an origin longitude between -180 and 180.");
      return;
    }
    if (latDest === null || latDest < -90 || latDest > 90) {
      setFormError("Enter a destination latitude between -90 and 90.");
      return;
    }
    if (lonDest === null || lonDest < -180 || lonDest > 180) {
      setFormError("Enter a destination longitude between -180 and 180.");
      return;
    }

    setBusy("proposal");
    try {
      await handlers.createProposal({
        origin: { lat: latOrigin, lon: lonOrigin },
        destination: { lat: latDest, lon: lonDest },
        note: note.trim(),
      });
      setNotice("Proposal sent.");
    } catch (error) {
      setActionError(userErrorMessage(error));
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="mx-auto w-full max-w-3xl space-y-6 px-4 py-8">
      <header className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            Session
          </h1>
          <div className="flex flex-col items-start gap-1 sm:items-end">
            <div className="flex flex-wrap items-center gap-3">
              <p className="rounded-full bg-slate-200 px-3 py-1 text-sm font-medium text-slate-800">
                You are the {meta.roleLabel.toLowerCase()}
              </p>
              <button
                type="button"
                onClick={() => handlers.leaveSession()}
                aria-describedby="sign-out-warning"
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-900 hover:bg-slate-50"
              >
                Sign out on this device
              </button>
            </div>
            <p id="sign-out-warning" className="text-xs text-slate-600">
              This device cannot get back into the session afterwards.
            </p>
          </div>
        </div>
        <dl className="grid grid-cols-1 gap-2 text-sm text-slate-700 sm:grid-cols-3">
          <div>
            <dt className="font-medium text-slate-500">Session ID</dt>
            <dd className="break-all font-mono text-xs">{sessionId}</dd>
          </div>
          <div>
            <dt className="font-medium text-slate-500">Session status</dt>
            <dd>{meta.status}</dd>
          </div>
          <div>
            <dt className="font-medium text-slate-500">State version</dt>
            <dd>{snapshot ? snapshot.version : "not loaded yet"}</dd>
          </div>
        </dl>
      </header>

      <ConnectionBanner connection={connection} error={connectionError} />

      {actionError ? (
        <p
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-950"
        >
          {actionError}
        </p>
      ) : null}
      {notice ? (
        <p
          role="status"
          className="rounded-lg border border-sky-300 bg-sky-50 px-4 py-3 text-sm text-sky-950"
        >
          {notice}
        </p>
      ) : null}

      {!snapshot ? (
        <section className="rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="text-lg font-semibold">Waiting for session state</h2>
          <p className="mt-1 text-sm text-slate-700">
            {connection === "failed"
              ? "The live session state could not be loaded."
              : "The live snapshot has not arrived yet."}
          </p>
        </section>
      ) : (
        <>
          {!isLive ? (
            <p
              data-stale="true"
              className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950"
            >
              This state is not live. Decisions and proposal changes are
              disabled until the connection is live again.
            </p>
          ) : null}

          <div className="grid gap-6">
            <section
              aria-labelledby="closures-heading"
              className="rounded-xl border border-slate-200 bg-white p-4"
            >
              <h2 id="closures-heading" className="text-lg font-semibold">
                Active closures
              </h2>
              {closures.length === 0 ? (
                <p className="mt-2 text-sm text-slate-700">
                  No active closures.
                </p>
              ) : (
                <ul className="mt-3 space-y-3">
                  {closures.map((closure) => (
                    <li
                      key={closure.id}
                      className="rounded-lg border border-slate-200 p-3"
                    >
                      <p className="font-medium">{closure.label}</p>
                      <p className="text-sm text-slate-700">
                        Blocks {closure.edge_ids.length} directed edge
                        {closure.edge_ids.length === 1 ? "" : "s"} ·{" "}
                        {closure.expires_at
                          ? `Expires ${formatExpiry(closure.expires_at)}`
                          : "No expiry"}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section
              aria-labelledby="pending-heading"
              className="rounded-xl border border-slate-200 bg-white p-4"
            >
              <h2 id="pending-heading" className="text-lg font-semibold">
                Pending proposal
              </h2>
              {pendingProposal ? (
                <div className="mt-3 space-y-3">
                  <p className="text-sm text-slate-700">
                    Origin: {formatCoordinate(pendingProposal.origin)} ·
                    Destination:{" "}
                    {formatCoordinate(pendingProposal.destination)}
                  </p>
                  {pendingProposal.note ? (
                    <p className="text-sm text-slate-700">
                      Note: {pendingProposal.note}
                    </p>
                  ) : null}
                  <p className="font-medium">
                    {formatEstimate(
                      pendingProposal.result.distance_m,
                      pendingProposal.result.duration_s,
                    )}
                  </p>
                  <p className="text-sm text-slate-700">
                    Expires {formatExpiry(pendingProposal.expires_at)}
                  </p>
                  {role === "guest" ? (
                    <div className="flex flex-wrap gap-3">
                      <button
                        type="button"
                        onClick={() =>
                          void handleDecision("accept", pendingProposal.id)
                        }
                        disabled={handlersLocked}
                        className="rounded-lg bg-emerald-700 px-4 py-2 font-medium text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Accept
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void handleDecision("decline", pendingProposal.id)
                        }
                        disabled={handlersLocked}
                        className="rounded-lg border border-slate-300 bg-white px-4 py-2 font-medium text-slate-900 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Decline
                      </button>
                    </div>
                  ) : (
                    <p className="text-sm text-slate-700">
                      Waiting for the guest to accept or decline.
                    </p>
                  )}
                </div>
              ) : (
                <p className="mt-2 text-sm text-slate-700">
                  No pending proposal.
                </p>
              )}
            </section>

            <section
              aria-labelledby="accepted-heading"
              className="rounded-xl border border-slate-200 bg-white p-4"
            >
              <h2 id="accepted-heading" className="text-lg font-semibold">
                Accepted proposal
              </h2>
              {acceptedProposal ? (
                <div className="mt-3 space-y-2">
                  <p className="text-sm text-slate-700">
                    Origin: {formatCoordinate(acceptedProposal.origin)} ·
                    Destination:{" "}
                    {formatCoordinate(acceptedProposal.destination)}
                  </p>
                  {acceptedProposal.note ? (
                    <p className="text-sm text-slate-700">
                      Note: {acceptedProposal.note}
                    </p>
                  ) : null}
                  <p className="font-medium">
                    {formatEstimate(
                      acceptedProposal.result.distance_m,
                      acceptedProposal.result.duration_s,
                    )}
                  </p>
                  {acceptedProposal.auto_accepted ? (
                    <p className="text-sm text-slate-700">Auto-accepted</p>
                  ) : null}
                  {acceptedProposal.decided_at ? (
                    <p className="text-sm text-slate-700">
                      Accepted {formatExpiry(acceptedProposal.decided_at)}
                    </p>
                  ) : null}
                </div>
              ) : (
                <p className="mt-2 text-sm text-slate-700">
                  No accepted proposal yet.
                </p>
              )}
            </section>

            <section
              aria-labelledby="declined-heading"
              className="rounded-xl border border-slate-200 bg-white p-4"
            >
              <h2 id="declined-heading" className="text-lg font-semibold">
                Declined proposal
              </h2>
              {declinedProposal ? (
                <div className="mt-3 space-y-2">
                  <p className="text-sm text-slate-700">
                    Origin: {formatCoordinate(declinedProposal.origin)} ·
                    Destination:{" "}
                    {formatCoordinate(declinedProposal.destination)}
                  </p>
                  {declinedProposal.note ? (
                    <p className="text-sm text-slate-700">
                      Note: {declinedProposal.note}
                    </p>
                  ) : null}
                  <p className="font-medium">
                    {formatEstimate(
                      declinedProposal.result.distance_m,
                      declinedProposal.result.duration_s,
                    )}
                  </p>
                  {declinedProposal.decided_at ? (
                    <p className="text-sm text-slate-700">
                      Declined {formatExpiry(declinedProposal.decided_at)}
                    </p>
                  ) : null}
                </div>
              ) : (
                <p className="mt-2 text-sm text-slate-700">
                  No declined proposal.
                </p>
              )}
            </section>

            <section
              aria-labelledby="settings-heading"
              className="rounded-xl border border-slate-200 bg-white p-4"
            >
              <h2 id="settings-heading" className="text-lg font-semibold">
                Settings
              </h2>
              <p className="mt-2 text-sm text-slate-700">
                Auto-accept host proposals:{" "}
                <span className="font-medium">
                  {settings?.auto_accept_host_proposals ? "On" : "Off"}
                </span>
              </p>
              {role === "guest" ? (
                <div className="mt-3 space-y-2">
                  <label className="flex items-center gap-2 text-sm font-medium">
                    <input
                      type="checkbox"
                      checked={autoAcceptValue}
                      onChange={(event) =>
                        void handleAutoAccept(event.target.checked)
                      }
                      disabled={handlersLocked}
                      className="h-4 w-4"
                    />
                    Auto-accept new host proposals
                  </label>
                  <p className="text-sm text-slate-700">
                    Off by default. You review each proposal before it is
                    accepted.
                  </p>
                  {autoAcceptValue ? (
                    <p
                      role="alert"
                      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm font-medium text-amber-950"
                    >
                      Warning: new host proposals are accepted automatically
                      without you reviewing them.
                    </p>
                  ) : null}
                </div>
              ) : (
                <p className="mt-2 text-sm text-slate-700">
                  Auto-accept is controlled by the guest.
                </p>
              )}
            </section>

            {role === "host" ? (
              <section
                aria-labelledby="create-proposal-heading"
                className="rounded-xl border border-slate-200 bg-white p-4"
              >
                <h2
                  id="create-proposal-heading"
                  className="text-lg font-semibold"
                >
                  Create proposal
                </h2>
                <p className="mt-1 text-sm text-slate-700">
                  Enter the origin and destination coordinates. The server
                  computes the route; the distance and duration shown are an
                  estimate.
                </p>
                <form
                  onSubmit={(event) => void handleCreateProposal(event)}
                  className="mt-4 space-y-4"
                >
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="space-y-1">
                      <label
                        htmlFor="origin-lat"
                        className="block text-sm font-medium"
                      >
                        Origin latitude
                      </label>
                      <input
                        id="origin-lat"
                        name="origin-lat"
                        type="number"
                        step="any"
                        min={-90}
                        max={90}
                        inputMode="decimal"
                        value={originLat}
                        onChange={(event) => setOriginLat(event.target.value)}
                        disabled={handlersLocked}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor="origin-lon"
                        className="block text-sm font-medium"
                      >
                        Origin longitude
                      </label>
                      <input
                        id="origin-lon"
                        name="origin-lon"
                        type="number"
                        step="any"
                        min={-180}
                        max={180}
                        inputMode="decimal"
                        value={originLon}
                        onChange={(event) => setOriginLon(event.target.value)}
                        disabled={handlersLocked}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor="destination-lat"
                        className="block text-sm font-medium"
                      >
                        Destination latitude
                      </label>
                      <input
                        id="destination-lat"
                        name="destination-lat"
                        type="number"
                        step="any"
                        min={-90}
                        max={90}
                        inputMode="decimal"
                        value={destLat}
                        onChange={(event) => setDestLat(event.target.value)}
                        disabled={handlersLocked}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor="destination-lon"
                        className="block text-sm font-medium"
                      >
                        Destination longitude
                      </label>
                      <input
                        id="destination-lon"
                        name="destination-lon"
                        type="number"
                        step="any"
                        min={-180}
                        max={180}
                        inputMode="decimal"
                        value={destLon}
                        onChange={(event) => setDestLon(event.target.value)}
                        disabled={handlersLocked}
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
                      />
                    </div>
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="proposal-note"
                      className="block text-sm font-medium"
                    >
                      Note (optional)
                    </label>
                    <input
                      id="proposal-note"
                      name="proposal-note"
                      type="text"
                      maxLength={280}
                      value={note}
                      onChange={(event) => setNote(event.target.value)}
                      disabled={handlersLocked}
                      className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
                    />
                  </div>
                  {formError ? (
                    <p role="alert" className="text-sm text-red-800">
                      {formError}
                    </p>
                  ) : null}
                  <button
                    type="submit"
                    disabled={handlersLocked}
                    className="rounded-lg bg-sky-700 px-4 py-2 font-medium text-white hover:bg-sky-800 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Create proposal
                  </button>
                </form>
              </section>
            ) : null}
          </div>
        </>
      )}
    </main>
  );
}
