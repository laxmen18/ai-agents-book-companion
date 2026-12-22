def describe(name: str, value, max_chars: int = 1200) -> str:
    """What the model sees. The value itself stays in the kernel."""
    if hasattr(value, "shape") and hasattr(value, "dtypes"):        # dataframe
        return (f"{name}: DataFrame {value.shape[0]}x{value.shape[1]}\n"
                f"columns: {dict(value.dtypes.astype(str))}\n"
                f"head:\n{value.head(3).to_string()}")
    if isinstance(value, (list, tuple, set)):
        n = len(value)
        sample = list(value)[:3]
        return (f"{name}: {type(value).__name__} of {n}\n"
                f"first 3: {sample!r}"[:max_chars])
    if isinstance(value, dict):
        keys = list(value)[:10]
        return (f"{name}: dict with {len(value)} keys\n"
                f"keys (up to 10): {keys!r}"[:max_chars])
    text = repr(value)
    return (f"{name}: {type(value).__name__}\n{text[:max_chars]}"
            + ("\n... truncated" if len(text) > max_chars else ""))
