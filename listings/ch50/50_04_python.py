@dataclass(frozen=True)
class Citation:
    doc_id: str
    start: int          # character offsets into the CANONICAL document text
    end: int
    quote: str          # the exact text, for verification and display
    claim: str          # which sentence of the answer this supports
