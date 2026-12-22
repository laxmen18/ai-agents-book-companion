@dataclass
class ConnectorState:
    source_id: str
    cursor: str | None            # opaque, from the source's own pagination
    watermark: datetime           # last successful completion
    phase: Phase                  # IDLE | LISTING | FETCHING | RECONCILING
    partial: list[str]            # ids listed but not yet fetched
    consecutive_empty: int        # section 46.9's stopped-connector detector
    last_error: str | None
