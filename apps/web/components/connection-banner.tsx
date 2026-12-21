import type { ConnectionStatus } from "@/lib/realtime/connection";

interface BannerCopy {
  title: string;
  detail: string;
  tone: string;
}

function copyFor(
  connection: ConnectionStatus,
  error: string | null,
): BannerCopy {
  switch (connection) {
    case "live":
      return {
        title: "Live",
        detail: "Updates are arriving in real time.",
        tone: "border-emerald-300 bg-emerald-50 text-emerald-950",
      };
    case "connecting":
      return {
        title: "Connecting",
        detail: "Waiting for the live session snapshot.",
        tone: "border-slate-300 bg-slate-100 text-slate-900",
      };
    case "reconnecting":
      return {
        title: "Reconnecting",
        detail:
          "Live updates are paused. Showing the last known state, which may be out of date.",
        tone: "border-amber-300 bg-amber-50 text-amber-950",
      };
    case "failed":
      return {
        title: "Connection failed",
        detail:
          error ?? "The live session connection could not be established.",
        tone: "border-red-300 bg-red-50 text-red-950",
      };
  }
}

export function ConnectionBanner({
  connection,
  error,
}: {
  connection: ConnectionStatus;
  error: string | null;
}) {
  const copy = copyFor(connection, error);
  return (
    <div
      role="status"
      aria-live="polite"
      data-connection={connection}
      className={`rounded-lg border px-4 py-3 text-sm ${copy.tone}`}
    >
      <p className="font-semibold">{copy.title}</p>
      <p>{copy.detail}</p>
    </div>
  );
}
