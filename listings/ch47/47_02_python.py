@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    parent_id: str          # the window returned on a hit
    heading_path: list[str] # section 46.3.2, prepended before embedding
    text: str               # ~250 tokens, what gets embedded
    span: tuple[int, int]   # offsets into the parent, for highlighting
