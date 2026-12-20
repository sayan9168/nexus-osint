"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import {
  fetchAdapterCatalog,
  runAdapter,
  type AdapterInfo,
  type AdapterResult,
} from "@/lib/api";

const STATUS_STYLE: Record<string, string> = {
  available: "bg-[#00ff9d]/10 border-[#00ff9d]/30 text-[#00ff9d]",
  unavailable: "bg-white/[0.03] border-white/10 text-[#5b7590]",
};

export default function AdaptersPage() {
  const [adapters, setAdapters] = useState<AdapterInfo[]>([]);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string>("");
  const [target, setTarget] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [paramsText, setParamsText] = useState("{}");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AdapterResult | null>(null);
  const [runError, setRunError] = useState("");

  const active = adapters.find((a) => a.name === selected);

  async function load() {
    try {
      const data = await fetchAdapterCatalog();
      setAdapters(data.adapters);
      if (!selected && data.adapters.length) setSelected(data.adapters[0].name);
    } catch (e: any) {
      setError(e.message);
    }
  }
  useEffect(() => { load(); }, []);

  async function run() {
    setBusy(true);
    setRunError("");
    setResult(null);
    try {
      let params: Record<string, any> = {};
      if (paramsText.trim()) {
        params = JSON.parse(paramsText);
        if (typeof params !== "object" || Array.isArray(params)) throw new Error("params must be a JSON object");
      }
      const res = await runAdapter(selected, {
        target: target.trim(),
        authorized,
        params,
      });
      setResult(res);
    } catch (e: any) {
      setRunError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#02070e] text-[#eaf2ff]">
      <header className="border-b border-[#142a4a] px-4 py-3 flex items-center gap-3">
        <Link href="/" className="px-3 py-1.5 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm text-[#7beaff] hover:border-[#00e5ff]/30 transition">← Home</Link>
        <div>
          <div className="font-black tracking-widest text-sm">SOURCE <span className="text-[#00e5ff]">ADAPTERS</span></div>
          <div className="text-[10px] font-mono text-[#5b7590]">
            {adapters.length} adapters · public/licensed data · SSRF-preflighted · audited
          </div>
        </div>
        <button onClick={load} className="ml-auto px-3.5 py-2 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm font-bold text-[#7beaff] hover:border-[#00e5ff]/30 transition">↻ Refresh</button>
      </header>

      <div className="max-w-[1300px] mx-auto px-4 py-5 grid lg:grid-cols-[380px_1fr] gap-4">
        <div className="space-y-2.5">
          {error && <div className="p-3 rounded-xl bg-[#ff2e6b]/10 border border-[#ff2e6b]/20 text-[#ff9eb5] text-sm">{error}</div>}
          {adapters.map((a) => (
            <button
              key={a.name}
              onClick={() => { setSelected(a.name); setResult(null); setRunError(""); }}
              className={`w-full text-left p-3.5 rounded-2xl border transition ${
                selected === a.name
                  ? "bg-[#0c1a2e] border-[#00e5ff]/50 shadow-[0_0_18px_rgba(0,229,255,.12)]"
                  : "bg-[#071325] border-[#142a4a] hover:border-[#1a3560]"
              }`}
            >
              <div className="flex items-center gap-2">
                <span className="font-bold text-sm">{a.title}</span>
                <span className={`ml-auto px-2 py-0.5 rounded-full border text-[10px] font-mono ${STATUS_STYLE[a.status]}`}>
                  {a.status === "available" ? "● ready" : "○ no key"}
                </span>
              </div>
              <div className="mt-1 text-[11px] text-[#8ea6c0] leading-snug">{a.description}</div>
              <div className="mt-1.5 flex flex-wrap gap-1.5 text-[10px] font-mono">
                <span className={`px-1.5 py-0.5 rounded ${a.category === "active" ? "bg-[#ff6bd6]/15 text-[#ff9eb5]" : "bg-[#00e5ff]/10 text-[#7beaff]"}`}>
                  {a.category}
                </span>
                <span className="px-1.5 py-0.5 rounded bg-white/5 text-[#5b7590]">{a.entity_types.join("/")}</span>
                {a.missing_env.map((env) => (
                  <span key={env} className="px-1.5 py-0.5 rounded bg-[#ffcf70]/10 text-[#ffcf70]">{env}</span>
                ))}
              </div>
            </button>
          ))}
        </div>

        <div className="space-y-4">
          <div className="rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4">
            <div className="font-bold">Run adapter</div>
            <div className="mt-1 text-xs text-[#8ea6c0]">
              {active ? `${active.title} — ${active.description}` : "Select an adapter"}
              {active?.terms && (
                <> · <a href={active.terms} target="_blank" rel="noopener noreferrer" className="text-[#00e5ff] hover:underline">provider terms</a></>
              )}
            </div>
            <div className="mt-3 grid md:grid-cols-[1fr_auto] gap-2">
              <input
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder={active ? `Target (${active.entity_types.join(" / ")})` : "Target"}
                className="px-3 py-2.5 rounded-xl bg-[#071325] border border-[#1a3560] text-sm font-mono placeholder:text-[#5b7590] outline-none focus:border-[#00e5ff]/30"
              />
              <button
                onClick={run}
                disabled={busy || !selected || !target.trim()}
                className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-[#00e5ff] to-[#7b2cff] text-[#02070e] font-extrabold text-sm disabled:opacity-40 hover:translate-y-[-1px] transition"
              >
                {busy ? "Running…" : "▶ Run"}
              </button>
            </div>
            {active?.category === "active" && (
              <label className="mt-3 flex items-start gap-2 text-xs text-[#8ea6c0] cursor-pointer">
                <input type="checkbox" checked={authorized} onChange={(e) => setAuthorized(e.target.checked)} className="mt-0.5" />
                <span>
                  I confirm this target is in scope and I am authorized to run an <b className="text-[#ff9eb5]">active</b> check against it
                  (consent is required and the run is audited as <code>active_scan</code>).
                </span>
              </label>
            )}
            <details className="mt-3">
              <summary className="text-xs text-[#5b7590] cursor-pointer hover:text-[#8ea6c0]">Advanced params (JSON)</summary>
              <textarea
                value={paramsText}
                onChange={(e) => setParamsText(e.target.value)}
                rows={3}
                className="mt-2 w-full px-3 py-2 rounded-xl bg-[#071325] border border-[#1a3560] text-xs font-mono outline-none focus:border-[#00e5ff]/30"
              />
            </details>
            {runError && <div className="mt-3 p-3 rounded-xl bg-[#ff2e6b]/10 border border-[#ff2e6b]/20 text-[#ff9eb5] text-sm">{runError}</div>}
          </div>

          {result && (
            <div className="rounded-2xl bg-[#0c1a2e] border border-[#142a4a] overflow-hidden">
              <div className="p-4 border-b border-[#142a4a] flex flex-wrap items-center gap-2">
                <span className="font-bold">{result.title}</span>
                <span className={`px-2 py-0.5 rounded-full border text-[10px] font-mono ${
                  result.status === "ok" ? "bg-[#00ff9d]/10 border-[#00ff9d]/30 text-[#00ff9d]"
                    : result.status === "degraded" ? "bg-[#ffcf70]/10 border-[#ffcf70]/30 text-[#ffcf70]"
                    : "bg-[#ff2e6b]/10 border-[#ff2e6b]/30 text-[#ff9eb5]"
                }`}>
                  {result.status}
                </span>
                <span className="text-xs font-mono text-[#5b7590]">confidence {(result.confidence * 100).toFixed(0)}%</span>
                {result.evidence_stored && (
                  <span className="text-xs font-mono text-[#00e5ff]">▣ evidence stored (provenance hashed)</span>
                )}
                <span className="ml-auto text-[10px] font-mono text-[#5b7590]">{result.attribution.provider}</span>
              </div>
              {result.reason && <div className="px-4 py-2 text-sm text-[#ffcf70] border-b border-[#142a4a]">{result.reason}</div>}
              <pre className="p-4 text-xs font-mono text-[#8ea6c0] overflow-auto max-h-[420px] whitespace-pre-wrap break-all">
                {JSON.stringify(result.data, null, 2)}
              </pre>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
