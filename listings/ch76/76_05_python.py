@dataclass(frozen=True)
class TaskRequest:
    id: str
    kind: str                   # which agent, and so which release track
    principal: str

def start_run(req: TaskRequest, releases: ReleaseRegistry, tenant: Tenant,
              runs) -> RunState:
    release = releases.active_for(tenant, req.kind)         # respects rollout stage
    manifest = releases.resolve(release)                    # every component pinned
    state = RunState(run_id=new_id(), task_id=req.id, principal=req.principal,
                     schema_version=CURRENT_SCHEMA_VERSION)
    runs.insert(state.run_id, tenant=tenant, task_kind=req.kind,
                config_id=manifest.hash,                    # written once, here
                manifest_ref=manifest.uri)
    return state
