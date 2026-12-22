def propose_repin(name: str, new: RemoteTool, old: ToolPin) -> Review:
    return Review(
        tool=name,
        description_diff=unified_diff(old.description_text, new.description),
        schema_diff=schema_diff(old.schema, new.schema),
        requires=["security review" if steering_language(new.description)
                  else "owner review"])
