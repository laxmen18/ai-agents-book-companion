@dataclass
class BuildDiagnostic:
    severity: Literal["error", "warning"]
    path: str
    line: int
    col: int | None
    code: str | None            # E0308, TS2345, ...
    message: str
    related: list["BuildDiagnostic"]   # "note:" and "help:" lines
