"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import type { InvitePublicResponse } from "@/lib/api/types";
import { getLocalStorage, writeLastSessionId } from "@/lib/auth/storage";
import { userErrorMessage } from "@/lib/errors";
import { getWebClient } from "@/lib/web-client";

type PreviewState =
  | { status: "loading" }
  | { status: "ready"; preview: InvitePublicResponse }
  | { status: "error"; message: string };

export function JoinView({ token }: { token: string }) {
  const router = useRouter();
  const [previewState, setPreviewState] = useState<PreviewState>({
    status: "loading",
  });
  const [reloadKey, setReloadKey] = useState(0);
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setPreviewState({ status: "loading" });

    async function load() {
      try {
        const client = getWebClient();
        const preview = await client.api.getInvitePublic(token);
        if (cancelled) return;
        if (client.auth.getTokenSync() !== null) {
          try {
            await client.api.getSession(preview.session_id);
            if (cancelled) return;
            writeLastSessionId(getLocalStorage(), preview.session_id);
            router.replace(`/s/${encodeURIComponent(preview.session_id)}`);
            return;
          } catch {
            if (cancelled) return;
            // Existing identity is not a member of this session (403/404),
            // or the check failed; show the normal preview/join flow.
          }
        }
        setPreviewState({ status: "ready", preview });
      } catch (error) {
        if (!cancelled) {
          setPreviewState({ status: "error", message: userErrorMessage(error) });
        }
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [token, reloadKey]);

  async function handleJoin(sessionId: string): Promise<void> {
    setJoining(true);
    setJoinError(null);
    try {
      const client = getWebClient();
      await client.api.joinSession(sessionId, token);
      writeLastSessionId(getLocalStorage(), sessionId);
      router.replace(`/s/${encodeURIComponent(sessionId)}`);
    } catch (error) {
      setJoinError(userErrorMessage(error));
      setJoining(false);
    }
  }

  return (
    <main className="mx-auto w-full max-w-2xl space-y-6 px-4 py-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
          Join a session
        </h1>
        <p className="text-sm text-slate-600">
          Review the invite before joining.
        </p>
      </header>

      {previewState.status === "loading" ? (
        <p role="status" className="text-slate-700">
          Loading invite…
        </p>
      ) : null}

      {previewState.status === "error" ? (
        <section className="space-y-4">
          <p
            role="alert"
            className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-950"
          >
            {previewState.message}
          </p>
          <div className="flex flex-wrap gap-4">
            <button
              type="button"
              onClick={() => setReloadKey((key) => key + 1)}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 font-medium hover:bg-slate-50"
            >
              Try again
            </button>
            <Link href="/" className="self-center text-sky-700 underline">
              Back to Waywise
            </Link>
          </div>
        </section>
      ) : null}

      {previewState.status === "ready" ? (
        <section
          aria-labelledby="invite-details-heading"
          className="space-y-4 rounded-xl border border-slate-200 bg-white p-4"
        >
          <div>
            <h2 id="invite-details-heading" className="text-lg font-semibold">
              Invitation details
            </h2>
            <p className="mt-1 text-sm text-slate-700">
              <span className="font-medium">
                {previewState.preview.host_display_name}
              </span>{" "}
              {previewState.preview.purpose}.
            </p>
          </div>

          <div className="space-y-2 text-sm leading-6 text-slate-700">
            <p>
              The host can propose route changes and road closures for this
              session. As the guest, you review proposals and choose to accept
              or decline them.
            </p>
            <p>
              Auto-accept is off by default. If you turn it on, new host
              proposals are accepted automatically without asking you.
            </p>
            <p>
              Limitation: this preview has no map, route editor, or
              turn-by-turn guest navigation. The host cannot accept proposals
              for you unless you enable auto-accept.
            </p>
            <p>
              Only join if you know and trust the person who sent you this
              invite link.
            </p>
          </div>

          {joinError ? (
            <p
              role="alert"
              className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-950"
            >
              {joinError}
            </p>
          ) : null}

          <button
            type="button"
            onClick={() =>
              void handleJoin(previewState.preview.session_id)
            }
            disabled={joining}
            className="rounded-lg bg-sky-700 px-5 py-3 font-medium text-white hover:bg-sky-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {joining ? "Joining…" : "Join session"}
          </button>
        </section>
      ) : null}
    </main>
  );
}
