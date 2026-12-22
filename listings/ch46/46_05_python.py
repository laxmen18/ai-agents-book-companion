def chunk_header(doc: Doc, path: list[str]) -> str:
    # Prepended before embedding AND kept at serve time (section 46.7).
    return f"{doc.title} > {' > '.join(path)}\n"
