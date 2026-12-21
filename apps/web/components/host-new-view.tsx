"use client";

import Link from "next/link";
import { useState } from "react";

import type { InviteResponse, SessionResponse } from "@/lib/api/types";
import { getLocalStorage, writeLastSessionId } from "@/lib/auth/storage";
import { userErrorMessage } from "@/lib/errors";
import { formatExpiry } from "@/lib/format";
import { buildInviteUrl } from "@/lib/invite";
import { getWebClient } from "@/lib/web-client";

type CreationState =
  | { status: "idle" }
  | { status: "creating" }
  | {
      status: "ready";
      session: SessionResponse;
      invite: InviteResponse;
      inviteUrl: string;
    };

type CopyState = "idle" | "copied" | "error";

export function HostNewView() {
  const [state, setState] = useState<CreationState>({ status: "idle" });
  const [error, setError] = useState<string | null>(null);
  const [copyState, setCopyState] = useState<CopyState>("idle");

  async function handleCreate(): Promise<void> {
    setState({ status: "creating" });
    setError(null);
    setCopyState("idle");
    try {
      const client = getWebClient();
      const session = await client.api.createSession();
      const invite = await client.api.createInvite(session.id);
      writeLastSessionId(getLocalStorage(), session.id);
      const inviteUrl = buildInviteUrl(window.location.origin, invite.token);
      setState({ status: "ready", session, invite, inviteUrl });
    } catch (err) {
      setError(userErrorMessage(err));
      setState({ status: "idle" });
    }
  }

  async function handleCopy(inviteUrl: string): Promise<void> {
    try {
      if (!navigator.clipboard) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(inviteUrl);
      setCopyState("copied");
    } catch {
      setCopyState("error");
    }
  }

  return (
    <main className="mx-auto w-full max-w-2xl space-y-6 px-4 py-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
          Start a session
        </h1>
        <p className="text-base leading-7 text-slate-700">
          Create a session to get a single invite link for a guest. Once they
          join, you can propose route changes and they decide whether to accept
          or decline them.
        </p>
        <p className="text-sm text-slate-600">
          This preview has no map or turn-by-turn navigation yet.
        </p>
      </header>

      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-950"
        >
          {error}
        </p>
      ) : null}

      {state.status !== "ready" ? (
        <div>
          <button
            type="button"
            onClick={() => void handleCreate()}
            disabled={state.status === "creating"}
            className="rounded-lg bg-sky-700 px-5 py-3 font-medium text-white hover:bg-sky-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {state.status === "creating" ? "Creating session…" : "Create session"}
          </button>
        </div>
      ) : (
        <section
          aria-labelledby="invite-heading"
          className="space-y-4 rounded-xl border border-slate-200 bg-white p-4"
        >
          <div>
            <h2 id="invite-heading" className="text-lg font-semibold">
              Invite your guest
            </h2>
            <p className="mt-1 text-sm text-slate-700">
              Share this link. It can be used by one guest to join the session.
            </p>
          </div>
          <div className="space-y-1">
            <label htmlFor="invite-link" className="block text-sm font-medium">
              Invite link
            </label>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                id="invite-link"
                name="invite-link"
                type="text"
                readOnly
                value={state.inviteUrl}
                onFocus={(event) => event.currentTarget.select()}
                className="w-full rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-sm"
              />
              <button
                type="button"
                onClick={() => void handleCopy(state.inviteUrl)}
                className="shrink-0 rounded-lg border border-slate-300 bg-white px-4 py-2 font-medium hover:bg-slate-50"
              >
                Copy invite link
              </button>
            </div>
          </div>
          <p
            role="status"
            aria-live="polite"
            className="text-sm text-slate-700"
          >
            {copyState === "copied"
              ? "Copied to clipboard."
              : copyState === "error"
                ? "Could not copy automatically. Select the link and copy it manually."
                : ""}
          </p>
          <p className="text-sm text-slate-700">
            Invite expires {formatExpiry(state.invite.expires_at)}.
          </p>
          <p className="text-sm text-slate-700">
            Session ID:{" "}
            <span className="break-all font-mono text-xs">
              {state.session.id}
            </span>
          </p>
          <div className="flex flex-wrap gap-4">
            <Link
              href={`/s/${encodeURIComponent(state.session.id)}`}
              className="rounded-lg bg-sky-700 px-4 py-2 font-medium text-white hover:bg-sky-800"
            >
              Open session
            </Link>
            <Link href="/" className="self-center text-sky-700 underline">
              Back to Waywise
            </Link>
          </div>
        </section>
      )}
    </main>
  );
}
