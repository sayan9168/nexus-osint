"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchUsageDashboard, type UsageDashboard } from "@/lib/api";

function Bar({ label, value, max, color }: { label: string; value: number; max: number; color: string }) {
  const pct = max > 0 ? Math.max(2, Math.round((value / max) * 100)) : 0;
  return (
    <div className="flex items-center gap-2 text-xs">
      <div className="w-[140px] shrink-0 truncate font-mono text-[#8ea6c0]" title={label}>{label}</div>
      <div className="flex-1 h-4 rounded-md bg-[#071325] border border-[#142a4a] overflow-hidden">
        <div className={`h-full ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <div className="w-10 text-right font-mono text-[#eaf2ff]">{value}</div>
    </div>
  );
}

function Histogram({ title, data, color }: { title: string; data: Record<string, number>; color: string }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = entries.reduce((m, [, v]) => Math.max(m, v), 0);
  return (
    <div className="rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4">
      <div className="text-[11px] font-mono tracking-widest text-[#5b7590] mb-3">{title}</div>
      {entries.length === 0 ? (
        <div className="text-xs text-[#5b7590] font-mono">no data</div>
      ) : (
        <div className="grid gap-2">
          {entries.map(([k, v]) => (
            <Bar key={k} label={k || "—"} value={v} max={max} color={color} />
          ))}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return (
    <div className="rounded-2xl bg-gradient-to-b from-[#0c1a2e] to-[#071325] border border-[#142a4a] p-4">
      <div className="text-[11px] font-mono tracking-widest text-[#5b7590]">{label}</div>
      <div className="mt-1 text-3xl font-black text-[#eaf2ff]">{value}</div>
      {sub && <div className="mt-1 text-[11px] font-mono text-[#5b7590]">{sub}</div>}
    </div>
  );
}

export default function DashboardPage() {
  const [data, setData] = useState<UsageDashboard | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetchUsageDashboard()
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <div className="min-h-screen bg-[#02070e] text-[#eaf2ff]">
      <header className="border-b border-[#142a4a] px-4 py-3 flex items-center gap-3">
        <Link href="/" className="px-3 py-1.5 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm text-[#7beaff] hover:border-[#00e5ff]/30 transition">← Home</Link>
        <div>
          <div className="font-black tracking-widest text-sm">USAGE <span className="text-[#00e5ff]">DASHBOARD</span></div>
          <div className="text-[10px] font-mono text-[#5b7590]">{data ? `generated ${String(data.generated_at).slice(0, 19).replace("T", " ")} UTC · ${data.note || ""}` : "loading…"}</div>
        </div>
        <button onClick={() => fetchUsageDashboard().then(setData).catch((e) => setError(e.message))} className="ml-auto px-3.5 py-2 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm font-bold text-[#7beaff] hover:border-[#00e5ff]/30 transition">↻ Refresh</button>
      </header>

      <div className="max-w-[1300px] mx-auto px-4 py-5">
        {error && <div className="mb-4 p-3 rounded-xl bg-[#ff2e6b]/10 border border-[#ff2e6b]/20 text-[#ff9eb5] text-sm">{error}</div>}
        {!data && !error && <div className="text-[#5b7590] font-mono text-sm">Loading platform metrics…</div>}

        {data && (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-5">
              <Stat label="CASES" value={data.cases.total} sub={Object.entries(data.cases.by_status).map(([k, v]) => `${k}: ${v}`).join(" · ") || "none"} />
              <Stat label="EVIDENCE" value={data.evidence.total} sub={`avg confidence ${(data.evidence.avg_confidence * 100).toFixed(1)}%`} />
              <Stat label="ENTITIES" value={data.entities.total} sub={`${data.relationships.total} relationships`} />
              <Stat label="AUDIT EVENTS" value={data.audit_events.total} sub={`${data.audit_events.last_24h} last 24h · ${data.audit_events.last_7d} last 7d`} />
            </div>

            <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
              <Histogram title="EVIDENCE BY SOURCE" data={data.evidence.by_source} color="bg-gradient-to-r from-[#00e5ff] to-[#00e5ff]/40" />
              <Histogram title="EVIDENCE FEEDBACK VERDICTS" data={data.evidence.by_verdict} color="bg-gradient-to-r from-[#7b2cff] to-[#7b2cff]/40" />
              <Histogram title="CASES BY STATUS" data={data.cases.by_status} color="bg-gradient-to-r from-[#00ff9d] to-[#00ff9d]/40" />
              <Histogram title="JOBS BY STATUS" data={data.jobs.by_status} color="bg-gradient-to-r from-[#ffcf70] to-[#ffcf70]/40" />
              <Histogram title="AGENT RUNS BY STATUS" data={data.agent_runs.by_status} color="bg-gradient-to-r from-[#ff6bd6] to-[#ff6bd6]/40" />
              <Histogram title="PIPELINE QUEUE" data={data.pipeline_queue.by_status} color="bg-gradient-to-r from-[#00e5ff] to-[#7b2cff]" />
              <Histogram title="USERS BY ROLE" data={data.users.by_role} color="bg-gradient-to-r from-[#8ea6c0] to-[#8ea6c0]/40" />
              <div className="rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4">
                <div className="text-[11px] font-mono tracking-widest text-[#5b7590] mb-3">REPORT FORMATS</div>
                <div className="flex flex-wrap gap-2">
                  {data.reports.formats.map((f) => (
                    <span key={f} className="px-3 py-1.5 rounded-lg bg-[#00e5ff]/10 border border-[#00e5ff]/30 text-[#7beaff] font-mono text-xs font-bold">{f.toUpperCase()}</span>
                  ))}
                </div>
                <div className="mt-3 text-[11px] text-[#5b7590] font-mono">md · html · json · pdf · docx — identical facts, identical provenance.</div>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
