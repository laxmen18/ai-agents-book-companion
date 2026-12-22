def stable_key(node: A11yNode) -> str:
    # Preference order: explicit test id, accessible name plus role,
    # then a structural path. Never a generated class name.
    return (node.attrs.get("data-testid")
            or (f"{node.role}:{node.name}" if node.name else None)
            or f"path:{node.dom_path_without_classes()}")
