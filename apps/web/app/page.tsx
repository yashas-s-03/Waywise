import Link from "next/link";

import { ReturnToSession } from "@/components/return-to-session";

export default function Home() {
  return (
    <main className="mx-auto flex min-h-[70vh] w-full max-w-2xl flex-col justify-center gap-6 px-4 py-12">
      <div className="space-y-3">
        <h1 className="text-3xl font-semibold tracking-tight">Waywise</h1>
        <p className="text-base leading-7 text-slate-700">
          Waywise lets a host propose route changes and a guest accept or decline
          them in a shared session.
        </p>
        <p className="text-base leading-7 text-slate-700">
          This preview covers the session flow only; there is no map or
          turn-by-turn navigation yet.
        </p>
      </div>
      <div className="flex flex-wrap gap-4">
        <Link
          href="/host/new"
          className="inline-flex items-center justify-center rounded-lg bg-sky-700 px-5 py-3 text-base font-medium text-white hover:bg-sky-800"
        >
          Start a session
        </Link>
        <ReturnToSession />
      </div>
    </main>
  );
}
