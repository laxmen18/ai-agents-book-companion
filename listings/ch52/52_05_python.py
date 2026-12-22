def chunk_file(path: str, src: bytes, lang, target: int = 300) -> list[Chunk]:
    tree = lang.parser.parse(src)
    out: list[Chunk] = []

    def emit(node, scope: list[str]) -> None:
        text = src[node.start_byte:node.end_byte].decode("utf8", "replace")
        n = count_tokens(text)
        header = f"{path} | {' > '.join(scope)}\n"          # always prepended

        if n <= target * 2:                                  # 1. fits: keep whole
            out.append(Chunk(path, node, header + text)); return

        children = [c for c in node.children if lang.is_chunkable(c)]
        if not children:                                     # 2. atomic and huge
            for i, window in enumerate(sliding(text, target, overlap=40)):
                out.append(Chunk(path, node, header
                                 + f"[part {i+1}]\n" + window))
            return

        for c in children:                                   # 3. recurse
            emit(c, scope + [name_of(c) or anon(c)])
        # The declaration line plus the docstring, without the body, so the
        # container itself is retrievable.
        out.append(Chunk(path, node, header + signature_and_doc(node)))

    for top in tree.root_node.children:
        emit(top, [name_of(top) or basename(path)])
    return out
