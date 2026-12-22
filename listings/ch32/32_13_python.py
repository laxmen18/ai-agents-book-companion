def phantoms(g: TaskGraph) -> list[str]:
    return [n.id for n in g.primitives()
            if not n.produces and n.done_when.kind == "model_says"]
