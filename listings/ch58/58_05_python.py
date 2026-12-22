PIPELINE = [
    Stage("extract",   ExtractAgent,   out=ExtractedFacts),
    Stage("normalize", NormalizeAgent, out=NormalizedFacts),
    Stage("analyze",   AnalyzeAgent,   out=Analysis),
    Stage("write",     WriteAgent,     out=Report),
]

def run_pipeline(stages, input_, ctx, deps) -> Artifact:
    artifact = input_
    for s in stages:
        artifact = s.agent.run(artifact, ctx=ctx.child(s.name))
        if not isinstance(artifact, s.out):              # a real type check
            raise StageContractViolation(s.name, type(artifact))
        ctx.checkpoint(s.name, artifact)                 # resumable per stage
    return artifact
