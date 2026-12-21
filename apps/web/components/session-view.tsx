"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { getLocalStorage, writeLastSessionId } from "@/lib/auth/storage";
import { userErrorMessage } from "@/lib/errors";
import { useSessionRealtime } from "@/lib/realtime/use-session-realtime";
import { getWebClient } from "@/lib/web-client";

import {
  SessionShell,
  type SessionActionHandlers,
  type SessionRole,
} from "./session-shell";

type Bootstrap =
  | { status: "loading" }
  | { status: "ready"; role: SessionRole }
  | { status: "error"; message: string };

export function SessionView({ sessionId }: { sessionId: string }) {
  const router = useRouter();
  const [bootstrap, setBootstrap] = useState<Bootstrap>({ status: "loading" });
  const ready = bootstrap.status === "ready";
  const realtime = useSessionRealtime(ready ? sessionId : null);
  const resync = realtime.resync;

  useEffect(() => {
    let cancelled = false;
    setBootstrap({ status: "loading" });

    async function load() {
      try {
        const client = getWebClient();
        const session = await client.api.getSession(sessionId);
        const userId = client.auth.getUserIdSync();
        const role: SessionRole | null =
          userId !== null && userId === session.host_id
            ? "host"
            : userId !== null && userId === session.guest_id
              ? "guest"
              : null;
        if (cancelled) return;
        if (role === null) {
          setBootstrap({
            status: "error",
            message: "You do not have access to this session.",
          });
          return;
        }
        writeLastSessionId(getLocalStorage(), session.id);
        setBootstrap({ status: "ready", role });
      } catch (error) {
        if (!cancelled) {
          setBootstrap({ status: "error", message: userErrorMessage(error) });
        }
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  const handlers = useMemo<SessionActionHandlers>(() => {
    async function run(
      action: (client: ReturnType<typeof getWebClient>) => Promise<unknown>,
    ): Promise<void> {
      const client = getWebClient();
      await action(client);
      await resync();
    }

    return {
      acceptProposal: (proposalId: string) =>
        run((client) => client.api.acceptProposal(sessionId, proposalId)),
      declineProposal: (proposalId: string) =>
        run((client) => client.api.declineProposal(sessionId, proposalId)),
      setAutoAccept: (enabled: boolean) =>
        run((client) => client.api.updateAutoAccept(sessionId, enabled)),
      leaveSession: () => {
        const client = getWebClient();
        client.auth.leave();
        router.replace("/");
      },
      hostMap: {
        getGraphInfo: () => getWebClient().api.getGraphInfo(),
        previewRoute: (payload, signal) =>
          getWebClient().api.previewRoute(sessionId, payload, { signal }),
        snapPoint: (coordinate, signal) =>
          getWebClient().api.snap(
            sessionId,
            { lat: coordinate.lat, lon: coordinate.lon },
            { signal },
          ),
        createClosure: (payload) =>
          run((client) => client.api.createClosure(sessionId, payload)),
        deleteClosure: (closureId) =>
          run((client) => client.api.deleteClosure(sessionId, closureId)),
        sendProposal: (input) =>
          run((client) =>
            client.api.createProposal(sessionId, {
              origin: input.origin,
              destination: input.destination,
              via_points: input.stops,
              use_closures: true,
              note: input.note,
            }),
          ),
        withdrawProposal: (proposalId) =>
          run((client) => client.api.withdrawProposal(sessionId, proposalId)),
      },
    };
  }, [sessionId, resync, router]);

  if (bootstrap.status === "loading") {
    return (
      <main className="mx-auto w-full max-w-3xl px-4 py-12">
        <h1 className="text-2xl font-semibold">Session</h1>
        <p role="status" className="mt-2 text-slate-700">
          Loading session…
        </p>
      </main>
    );
  }

  if (bootstrap.status === "error") {
    return (
      <main className="mx-auto w-full max-w-3xl space-y-4 px-4 py-12">
        <h1 className="text-2xl font-semibold">Session unavailable</h1>
        <p
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-red-950"
        >
          {bootstrap.message}
        </p>
        <Link href="/" className="text-sky-700 underline">
          Back to Waywise
        </Link>
      </main>
    );
  }

  return (
    <SessionShell
      sessionId={sessionId}
      role={bootstrap.role}
      state={realtime.state}
      connection={realtime.connection}
      connectionError={realtime.error}
      handlers={handlers}
    />
  );
}
