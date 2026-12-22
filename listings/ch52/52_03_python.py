# Indexed once per symbol; the embedding is of `summary`, the payload is `code`.
@dataclass
class SymbolChunk:
    symbol: str                # fully qualified
    path: str
    span: tuple[int, int]
    code: str
    summary: str               # "validates that a customer's region is
                               #  eligible for the requested tier"
    embedding: list[float]     # of summary, not of code
