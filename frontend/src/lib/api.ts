import type { TransformInfo } from "@/lib/types";
const API=process.env.NEXT_PUBLIC_API_URL||"http://localhost:8000/api/v1";
export type InvestigationResult={status:string;report:string;entities_found:number;correlations_found:number;transforms_executed:string[]};
export type ApiGraphNode={id:string;label:string;value:string;properties?:Record<string,unknown>};
export type ApiGraphEdge={source:string;target:string;type:string;properties?:Record<string,unknown>};
export type ApiGraph={nodes:ApiGraphNode[];edges:ApiGraphEdge[];total_nodes?:number;total_edges?:number};
export type ApiTransform={name:string;description?:string;input_type?:string;input_types?:string[];output_types?:string[];[key:string]:unknown};
function authHeaders():HeadersInit{const token=typeof window!=="undefined"?localStorage.getItem("nexus_token"):null;if(!token)throw new Error("Authentication required");return {Authorization:`Bearer ${token}`};}
async function request<T>(path:string,init?:RequestInit):Promise<T>{const response=await fetch(`${API}${path}`,{...init,headers:{"Content-Type":"application/json",...authHeaders(),...(init?.headers||{})}});const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error((data as any).detail||`HTTP ${response.status}`);return data as T;}
export async function triggerInvestigation(target:string,goal:string,maxIterations:number):Promise<InvestigationResult>{
 const token=typeof window!=="undefined"?localStorage.getItem("nexus_token"):null;
 if(!token)throw new Error("Authentication required");
 const response=await fetch(`${API}/agent/investigate`,{method:"POST",headers:{"Content-Type":"application/json",Authorization:`Bearer ${token}`},body:JSON.stringify({target,goal,max_iterations:Math.max(1,Math.min(maxIterations,20))})});
 const data=await response.json().catch(()=>({}));
 if(!response.ok)throw new Error(data.detail||`HTTP ${response.status}`);
 return data as InvestigationResult;
}
export async function deleteEntity(entityId:string):Promise<{status:string;id:string}>{return request(`/entities/${encodeURIComponent(entityId)}`,{method:"DELETE"});}
export async function listTransforms():Promise<TransformInfo[]>{const data=await request<{transforms:ApiTransform[]}>("/transforms/");return (data.transforms||[]).map(t=>({name:t.name,input_type:t.input_type||t.input_types?.[0]||"Unknown",output_types:t.output_types||[],description:t.description}));}
export async function fetchFullGraph():Promise<ApiGraph>{return request<ApiGraph>("/graph/full");}
export async function executeTransform(transformName:string,entityType:string,entityValue:string,parameters:Record<string,unknown>={}){return request<any>("/transforms/execute",{method:"POST",body:JSON.stringify({transform_name:transformName,entity_type:entityType,entity_value:entityValue,parameters,async_execution:false})});}

// ── Phase 4: usage dashboard + report downloads ─────────────────────────────
export type UsageDashboard={
  model:string;generated_at:string;
  cases:{total:number;by_status:Record<string,number>};
  evidence:{total:number;by_source:Record<string,number>;by_verdict:Record<string,number>;avg_confidence:number};
  entities:{total:number};relationships:{total:number};
  jobs:{total:number;by_status:Record<string,number>};
  agent_runs:{total:number;by_status:Record<string,number>};
  pipeline_queue:{by_status:Record<string,number>};
  audit_events:{total:number;last_24h:number;last_7d:number};
  users:{total:number;by_role:Record<string,number>};
  reports:{formats:string[]};note?:string;
};
export async function fetchUsageDashboard():Promise<UsageDashboard>{return request<UsageDashboard>("/usage/dashboard");}

/** Authenticated file download (browser <a href> cannot send a Bearer token). */
export async function downloadAuthed(path:string,filename:string):Promise<void>{
  const token=localStorage.getItem("nexus_token")||"";
  const r=await fetch(API+path,{headers:{Authorization:`Bearer ${token}`}});
  if(!r.ok)throw new Error(`Download failed: HTTP ${r.status}`);
  const blob=await r.blob();
  const url=URL.createObjectURL(blob);
  const a=document.createElement("a");
  a.href=url;a.download=filename;document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}

// ── Phase 5: source adapters ────────────────────────────────────────────────
export type AdapterInfo={
  name:string;title:string;description:string;category:"passive"|"active";
  entity_types:string[];source_id:string;provider:string;terms:string;
  env_required:string[];status:"available"|"unavailable";missing_env:string[];
};
export type AdapterResult={
  adapter:string;title:string;category:string;target:string;target_type:string;
  observed_at:string;attribution:{source_id:string;provider:string;terms:string};
  status:"ok"|"degraded"|"error";reason:string|null;data:Record<string,any>;
  confidence:number;evidence_stored?:boolean;
};
export async function fetchAdapterCatalog():Promise<{adapters:AdapterInfo[]}>{
  return request<{adapters:AdapterInfo[]}>("/adapters/catalog");
}
export async function runAdapter(adapter:string,body:{target:string;case_id?:string;authorized?:boolean;params?:Record<string,any>}):Promise<AdapterResult>{
  return request<AdapterResult>(`/adapters/${encodeURIComponent(adapter)}/run`,{
    method:"POST",body:JSON.stringify(body),
  });
}
