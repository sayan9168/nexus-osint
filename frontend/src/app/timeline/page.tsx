"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { downloadAuthed } from "@/lib/api";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

type Case = { id: string; name: string; status: string; evidence: any[]; targets: string[] };
type Evidence = { source: string; target: string; observed_at: string; confidence: number; provenance_hash?: string; data?: any };

const FORMATS = ["md", "html", "json", "pdf", "docx"] as const;

export default function TimelinePage() {
  const [cases, setCases] = useState<Case[]>([]);
  const [caseId, setCaseId] = useState("");
  const [ev, setEv] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState("");
  const [ready, setReady] = useState(false);

  async function api(path: string, token: string): Promise<any> {
    const r = await fetch(API + path, { headers: { Authorization: `Bearer ${token}` } });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
    return d;
  }

  useEffect(() => {
    const token = localStorage.getItem("nexus_token");
    if (!token) { setError("Authentication required — sign in on the home page."); setReady(true); return; }
    api("/cases/", token)
      .then((list: Case[]) => {
        setCases(list);
        const fromUrl = new URLSearchParams(window.location.search).get("case");
        const initial = (fromUrl && list.find((c) => c.id === fromUrl)) || list[0];
        if (initial) setCaseId(initial.id);
        else setError("No cases yet — create an investigation first.");
      })
      .catch((e) => setError(e.message))
      .finally(() => setReady(true));
  }, []);

  useEffect(() => {
    if (!caseId) { setEv([]); return; }
    const token = localStorage.getItem("nexus_token") || "";
    api(`/cases/${caseId}`, token)
      .then((c: Case) => {
        const sorted = [...(c.evidence || [])].sort((a: Evidence, b: Evidence) =>
          String(b.observed_at || "").localeCompare(String(a.observed_at || ""))
        );
        setEv(sorted);
      })
      .catch((e) => setError(e.message));
  }, [caseId]);

  async function download(fmt: string) {
    if (!caseId) return;
    setDownloading(fmt);
    setError("");
    try {
      await downloadAuthed(`/reports/${caseId}.${fmt}`, `nexus-report-${caseId}.${fmt}`);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setDownloading("");
    }
  }

  const selected = cases.find((c) => c.id === caseId) || null;
  const days = new Set(ev.map((e) => String(e.observed_at || "").slice(0, 10))).size;

  return (
    <div className="min-h-screen bg-[#02070e] text-[#eaf2ff]">
      <header className="border-b border-[#142a4a] px-4 py-3 flex flex-wrap items-center gap-3">
        <Link href="/" className="px-3 py-1.5 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm text-[#7beaff] hover:border-[#00e5ff]/30 transition">← Home</Link>
        <div>
          <div className="font-black tracking-widest text-sm">CASE <span className="text-[#00e5ff]">TIMELINE</span></div>
          <div className="text-[10px] font-mono text-[#5b7590]">{ev.length} evidence · {days} active days · newest first</div>
        </div>
        <select
          value={caseId}
          onChange={(e) => setCaseId(e.target.value)}
          className="ml-auto max-w-[320px] px-3 py-2 rounded-xl bg-[#0a1830] border border-[#1a3560] text-sm outline-none focus:border-[#00e5ff]/30"
        >
          <option value="">Select a case…</option>
          {cases.map((c) => (
            <option key={c.id} value={c.id}>{c.name} · {c.status}</option>
          ))}
        </select>
      </header>

      <div className="max-w-[1100px] mx-auto px-4 py-5">
        {error && <div className="mb-4 p-3 rounded-xl bg-[#ff2e6b]/10 border border-[#ff2e6b]/20 text-[#ff9eb5] text-sm">{error}</div>}

        {selected && (
          <div className="mb-5 rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4">
            <div className="flex flex-wrap items-center gap-3">
              <div>
                <div className="font-bold">{selected.name}</div>
                <div className="text-xs font-mono text-[#5b7590]">{selected.id} · {selected.status} · targets: {selected.targets?.join(", ") || "—"}</div>
              </div>
              <div className="ml-auto flex flex-wrap gap-1.5">
                {FORMATS.map((f) => (
                  <button
                    key={f}
                    onClick={() => download(f)}
                    disabled={!!downloading}
                    className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
                      f === "pdf" || f === "docx"
                        ? "bg-[#00e5ff]/10 border-[#00e5ff]/30 text-[#7beaff] hover:border-[#00e5ff]/60"
                        : "bg-white/[0.03] border-white/10 text-[#8ea6c0] hover:text-white"
                    } disabled:opacity-50`}
                  >
                    {downloading === f ? "…" : `↓ ${f.toUpperCase()}`}
                  </button>
                ))}
              </div>
            </div>
            <div className="mt-2 text-[11px] font-mono text-[#5b7590]">
              Exports share one evidence bundle — same facts and provenance in every format.
            </div>
          </div>
        )}

        {!ready && <div className="text-[#5b7590] font-mono text-sm">Loading…</div>}

        {ready && caseId && ev.length === 0 && !error && (
          <div className="text-[#5b7590] font-mono text-sm">No evidence recorded for this case yet.</div>
        )}

        <div className="relative pl-5">
          <div className="absolute left-[7px] top-2 bottom-2 w-px bg-gradient-to-b from-[#00e5ff]/60 via-[#7b2cff]/40 to-transparent" />
          {ev.map((e, i) => (
            <div key={i} className="relative mb-4">
              <span className="absolute -left-5 top-4 w-2.5 h-2.5 rounded-full bg-[#00e5ff] shadow-[0_0_8px_#00e5ff]" />
              <div className="rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4 hover:border-[#00e5ff]/30 transition">
                <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                  <span className="px-2 py-0.5 rounded-full bg-[#7b2cff]/15 border border-[#7b2cff]/30 text-[#c4a8ff]">{e.source}</span>
                  <span className="text-[#5b7590]">{String(e.observed_at || "").replace("T", " ").slice(0, 19)}</span>
                  <span className="ml-auto px-2 py-0.5 rounded-full bg-white/5 border border-white/10 text-[#8ea6c0]">
                    confidence {(Number(e.confidence || 0) * 100).toFixed(0)}%
                  </span>
                </div>
                <div className="mt-2 font-bold break-all">{e.target}</div>
                {e.data && Object.keys(e.data).length > 0 && (
                  <div className="mt-1 text-xs text-[#8ea6c0] font-mono break-all">
                    {Object.entries(e.data).slice(0, 4).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · ")}
                  </div>
                )}
                {e.provenance_hash && (
                  <div className="mt-2 text-[10px] font-mono text-[#5b7590] break-all">▣ {e.provenance_hash}</div>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
