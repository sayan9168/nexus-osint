from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from api.security import require_permission
from osint_core.cases import store
from osint_core.models import Evidence
from osint_core.persistence import db
from osint_core.intelligence import merge_relationship
router=APIRouter()
class TaskImport(BaseModel):
 title:str=Field(min_length=1,max_length=200);description:str="";status:str="open";assignee:str|None=None;priority:str="medium";created_by:str=""
class ImportBundle(BaseModel):
 schema_version:str="2.2";name:str=Field(min_length=1,max_length=120);description:str="";targets:list[str]=[];notes:list[str]=[];evidence:list[Evidence]=[];relationships:list[dict]=[];tasks:list[TaskImport]=[]
@router.get("/{case_id}/bundle.json")
def export_bundle(case_id:str,user=Depends(require_permission("case:read"))):
 """Portable case bundle (Phase 6): schema 2.2 adds tasks; notes carry authors."""
 c=store.get(case_id)
 if not c:raise HTTPException(404,"Case not found")
 entities=[dict(r) for r in db.execute("SELECT * FROM entities WHERE case_id=?",(case_id,))];rels=[dict(r) for r in db.execute("SELECT * FROM relationships WHERE case_id=?",(case_id,))]
 from osint_core.tasks import list_tasks
 tasks=[t.model_dump(mode="json") for t in list_tasks(case_id)]
 return {"schema_version":"2.2","exported_at":c.created_at.isoformat(),"case":c.model_dump(mode="json"),"tasks":tasks,"entities":entities,"relationships":rels}
@router.post("/import")
def import_bundle(bundle:ImportBundle,user=Depends(require_permission("case:write"))):
 if bundle.schema_version not in {"2.0","2.1","2.2"}:raise HTTPException(400,"unsupported schema version")
 c=store.create(bundle.name,bundle.description)
 for t in bundle.targets:store.add_target(c.id,t)
 for n in bundle.notes:store.add_note(c.id,n,author=user["username"])
 for e in bundle.evidence:store.add_evidence(c.id,e)
 for r in bundle.relationships:
  try:merge_relationship(c.id,r["source_entity"],r["target_entity"],r["relation"],float(r.get("confidence",.5)))
  except (KeyError,ValueError):continue
 # Phase 6: restore tasks (statuses/assignees preserved; author falls back to importer)
 from osint_core.tasks import VALID_PRIORITIES,VALID_STATUSES,create_task
 for t in bundle.tasks:
  status=t.status if t.status in VALID_STATUSES else "open"
  priority=t.priority if t.priority in VALID_PRIORITIES else "medium"
  assignee=t.assignee
  if assignee and not db.execute("SELECT username FROM users WHERE username=?",(assignee,)):assignee=None
  create_task(c.id,title=t.title,description=t.description,assignee=assignee,priority=priority,created_by=t.created_by or user["username"],status=status)
 return store.get(c.id)
