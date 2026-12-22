@dataclass
class StructuredEdit:
    op: Literal["replace_body", "add_param", "rename", "insert_after"]
    target: str                # fully qualified symbol
    payload: str
