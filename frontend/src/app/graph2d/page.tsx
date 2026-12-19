"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  Position,
  type Node,
  type Edge,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { fetchFullGraph, type ApiGraph } from "@/lib/api";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";
const MAX_NODES = 300;
const MAX_EDGES = 600;

type NxnData = { label: string; kind: string };
type NxnNode = Node<NxnData>;

function NxnNodeComponent({ data }: NodeProps<NxnNode>) {
  return (
    <div className="px-3 py-2 rounded-xl bg-[#0c1a2e] border border-[#00e5ff]/40 shadow-[0_0_14px_rgba(0,229,255,.18)] min-w-[110px] max-w-[220px]">
      <div className="text-[10px] font-mono tracking-widest text-[#00e5ff] uppercase">{data.kind}</div>
      <div className="text-sm font-bold text-[#eaf2ff] truncate" title={data.label}>{data.label}</div>
    </div>
  );
}
const nodeTypes = { nxn: NxnNodeComponent };

/** Deterministic circle layout — stable across renders, no physics needed. */
function layoutCircle(graph: ApiGraph): { nodes: NxnNode[]; edges: Edge[] } {
  const nodes = graph.nodes.slice(0, MAX_NODES);
  const ids = new Set(nodes.map((n) => n.id));
  const n = Math.max(nodes.length, 1);
  const radius = 180 + n * 6;
  const placed: NxnNode[] = nodes.map((node, i) => {
    const angle = (2 * Math.PI * i) / n - Math.PI / 2;
    return {
      id: node.id,
      type: "nxn",
      position: { x: Math.cos(angle) * radius + 400, y: Math.sin(angle) * radius + 300 },
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
      data: { label: node.label || node.id, kind: (node as any).type || "entity" },
    };
  });
  const edges: Edge[] = [];
  for (const e of graph.edges) {
    if (edges.length >= MAX_EDGES) break;
    if (!ids.has(e.source) || !ids.has(e.target) || e.source === e.target) continue;
    edges.push({
      id: `${e.source}->${e.target}`,
      source: e.source,
      target: e.target,
      label: e.type,
      animated: false,
      style: { stroke: "#1a3560" },
    });
  }
  return { nodes: placed, edges };
}

export default function Graph2DPage() {
  const [graph, setGraph] = useState<ApiGraph | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedCase, setSelectedCase] = useState<string>("");

  async function load() {
    try {
      const token = localStorage.getItem("nexus_token");
      if (!token) { setError("Authentication required — sign in on the home page."); return; }
      const data = await fetchFullGraph();
      setGraph(data);
    } catch (e: any) {
      setError(e.message);
    }
  }

  useEffect(() => {
    load();
    // case id via ?case= (kept for deep links; graph endpoint is platform-wide)
    const p = new URLSearchParams(window.location.search);
    setSelectedCase(p.get("case") || "");
  }, []);

  const { nodes, edges } = useMemo(() => (graph ? layoutCircle(graph) : { nodes: [], edges: [] }), [graph]);
  const selectedNode = useMemo(() => nodes.find((x) => x.id === selected) || null, [nodes, selected]);

  return (
    <div className="min-h-screen bg-[#02070e] text-[#eaf2ff]">
      <header className="border-b border-[#142a4a] px-4 py-3 flex items-center gap-3">
        <Link href="/" className="px-3 py-1.5 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm text-[#7beaff] hover:border-[#00e5ff]/30 transition">← Home</Link>
        <div>
          <div className="font-black tracking-widest text-sm">2D GRAPH <span className="text-[#00e5ff]">REACT FLOW</span></div>
          <div className="text-[10px] font-mono text-[#5b7590]">
            {graph ? `${nodes.length}/${graph.nodes.length} nodes · ${edges.length}/${graph.edges.length} edges (capped ${MAX_NODES}/${MAX_EDGES})` : "loading…"}
            {selectedCase ? ` · case ${selectedCase.slice(0, 8)}` : ""}
          </div>
        </div>
        <button onClick={load} className="ml-auto px-3.5 py-2 rounded-xl bg-[#0c1a2e] border border-[#1a3560] text-sm font-bold text-[#7beaff] hover:border-[#00e5ff]/30 transition">↻ Refresh</button>
      </header>

      {error && <div className="m-4 p-3 rounded-xl bg-[#ff2e6b]/10 border border-[#ff2e6b]/20 text-[#ff9eb5] text-sm">{error}</div>}

      <div className="relative" style={{ height: "calc(100vh - 61px)" }}>
        {graph && (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodeClick={(_, node) => setSelected(node.id)}
            onPaneClick={() => setSelected(null)}
            fitView
            proOptions={{ hideAttribution: true }}
            minZoom={0.1}
            maxZoom={2}
          >
            <Background color="#142a4a" gap={24} />
            <Controls showInteractive={false} />
            <MiniMap pannable zoomable nodeColor={() => "#00e5ff"} maskColor="rgba(2,7,14,.75)" />
          </ReactFlow>
        )}
        {!graph && !error && (
          <div className="absolute inset-0 grid place-items-center text-[#5b7590] font-mono text-sm">Loading relationship graph…</div>
        )}
        {selectedNode && (
          <div className="absolute top-3 right-3 w-[300px] rounded-2xl bg-[#0c1a2e] border border-[#142a4a] p-4 shadow-[0_16px_50px_rgba(0,0,0,.5)]">
            <div className="text-[10px] font-mono tracking-widest text-[#00e5ff]">{(selectedNode.data as any).kind}</div>
            <div className="font-bold break-all">{(selectedNode.data as any).label}</div>
            <div className="mt-2 text-xs font-mono text-[#5b7590] break-all">id: {selectedNode.id}</div>
            <button onClick={() => setSelected(null)} className="mt-3 w-full py-2 rounded-xl bg-white/5 border border-white/10 text-xs text-[#8ea6c0] hover:text-white transition">Close</button>
          </div>
        )}
      </div>
    </div>
  );
}
