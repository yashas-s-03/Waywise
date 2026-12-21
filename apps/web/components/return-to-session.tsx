"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { isApiError } from "@/lib/api/errors";
import {
  clearLastSessionId,
  getLocalStorage,
  readLastSessionId,
} from "@/lib/auth/storage";
import { getWebClient } from "@/lib/web-client";

export function ReturnToSession() {
  const [sessionId, setSessionId] = useState<string | null>(null);

  useEffect(() => {
    const storage = getLocalStorage();
    const stored = readLastSessionId(storage);
    if (!stored) return;
    let cancelled = false;

    async function check(id: string) {
      try {
        const client = getWebClient();
        await client.api.getSession(id);
        if (!cancelled) {
          setSessionId(id);
        }
      } catch (error) {
        if (
          !cancelled &&
          isApiError(error) &&
          (error.status === 403 || error.status === 404)
        ) {
          clearLastSessionId(storage);
        }
      }
    }

    void check(stored);
    return () => {
      cancelled = true;
    };
  }, []);

  if (!sessionId) {
    return null;
  }

  return (
    <Link
      href={`/s/${encodeURIComponent(sessionId)}`}
      className="inline-flex items-center justify-center rounded-lg border border-slate-300 bg-white px-5 py-3 text-base font-medium text-sky-700 hover:bg-slate-50"
    >
      Return to your session
    </Link>
  );
}
