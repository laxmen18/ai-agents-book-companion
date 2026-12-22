def should_decompose(q: str, model) -> list[str]:
    # One cheap classification, not a plan. Most questions return [q].
    if not model.classify(q, "Does answering this require information "
                             "about two or more distinct things?"):
        return [q]
    return model.decompose(q, max_parts=4)
