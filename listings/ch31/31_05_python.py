def check_collapse(ctx, rs, floor: float = 0.35) -> str | None:
    m = collapse_metrics(ctx)
    if m["verbatim_ratio"] < floor:
        return ("verbatim_ratio below floor; hand off rather than compact "
                "again (section 54.3)")
    if rs.id_density_trend(window=10) < -0.5:
        return "identifier density falling; specifics are being lost"
    return None
