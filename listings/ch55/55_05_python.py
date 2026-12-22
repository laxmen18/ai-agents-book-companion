def observe_diff(prev: Observation, cur: Observation) -> str:
    d = diff_nodes(prev.nodes, cur.nodes)
    if d.is_large():                        # navigation: send the whole thing
        return cur.render()
    return render_changes(added=d.added, removed=d.removed,
                          changed=d.changed, unchanged_count=len(d.same))
