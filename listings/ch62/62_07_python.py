AGENT = AgentSpec(
    reader=ReaderSpec(tools=["fetch", "search"], egress="deny",
                      credentials=[], output=ProductFinding),
    actor=ActorSpec(tools=["place_order"], capability_ttl_s=600,
                    reads_untrusted=False),
    gates=[Gate(on=Effect.SPEND, require="user_confirmation")],
)

def validate(spec: AgentSpec) -> list[str]:
    errs = []
    if spec.reader.credentials:           errs.append("reader holds credentials")
    if spec.reader.egress != "deny":      errs.append("reader has egress")
    if spec.actor.reads_untrusted:        errs.append("actor reads untrusted text")
    if has_free_text(spec.reader.output): errs.append("free text crosses the boundary")
    return errs
