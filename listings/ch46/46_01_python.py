def fetch_since(source, watermark: datetime) -> Iterator[Doc]:
    # Overlap: re-fetch a window to survive clock skew and late writes.
    cursor = watermark - timedelta(minutes=OVERLAP_MIN)
    for raw in source.list_changed(since=cursor):
        doc = source.fetch(raw.id)
        doc.content_sha = sha256(normalize(doc.body))   # AFTER normalization
        yield doc

def should_reindex(doc: Doc, known: dict[str, str]) -> bool:
    return known.get(doc.id) != doc.content_sha         # the only real test
