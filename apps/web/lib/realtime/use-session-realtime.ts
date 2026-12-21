"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getWebClient } from "@/lib/web-client";

import {
  SessionRealtimeConnection,
  type ConnectionStatus,
} from "./connection";
import { initialRealtimeState, type RealtimeState } from "./reducer";

export interface SessionRealtimeView {
  state: RealtimeState;
  connection: ConnectionStatus;
  error: string | null;
  resync: () => Promise<void>;
}

const initialView: {
  state: RealtimeState;
  connection: ConnectionStatus;
  error: string | null;
} = {
  state: initialRealtimeState,
  connection: "connecting",
  error: null,
};

/** Connect to one session's realtime stream for the lifetime of a component. */
export function useSessionRealtime(
  sessionId: string | null,
): SessionRealtimeView {
  const [view, setView] = useState(initialView);
  const connectionRef = useRef<SessionRealtimeConnection | null>(null);

  useEffect(() => {
    connectionRef.current?.stop();
    connectionRef.current = null;
    setView(initialView);
    if (!sessionId) return;

    let client;
    try {
      client = getWebClient();
    } catch {
      setView({
        state: initialRealtimeState,
        connection: "failed",
        error: "The app is not configured to reach the server.",
      });
      return;
    }

    const connection = new SessionRealtimeConnection({
      sessionId,
      auth: client.auth,
      api: client.api,
      onUpdate: (update) => {
        setView({
          state: update.state,
          connection: update.connection,
          error: update.error,
        });
      },
    });
    connectionRef.current = connection;
    connection.start();

    return () => {
      connection.stop();
      if (connectionRef.current === connection) {
        connectionRef.current = null;
      }
    };
  }, [sessionId]);

  const resync = useCallback(async () => {
    await connectionRef.current?.resyncFromRest();
  }, []);

  return { ...view, resync };
}
