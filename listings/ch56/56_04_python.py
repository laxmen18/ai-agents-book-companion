def check_position(state: FlowState, obs: Observation) -> Position:
    if not re.match(state.url_pattern, obs.url):
        return Position.lost(f"expected a URL matching {state.url_pattern}, "
                             f"got {obs.url}")
    missing = [l for l in state.landmarks if not obs.has_landmark(l)]
    if missing:
        return Position.drifted(missing)
    return Position.ok()
