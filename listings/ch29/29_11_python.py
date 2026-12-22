def delete_cascade(memory_id: str, stores) -> DeleteReport:
    to_delete, frontier = {memory_id}, {memory_id}
    while frontier:                    # transitive: abstractions of abstractions
        children = stores.derivations.derived_from(frontier)
        frontier = children - to_delete
        to_delete |= frontier
    # An abstraction may have other surviving sources. Rebuild it rather
    # than deleting it, or it takes unrelated memories down with it.
    rebuilt = [m for m in to_delete
               if stores.derivations.other_sources_exist(m, excluding=to_delete)]
    stores.semantic.delete(to_delete - set(rebuilt))
    for m in rebuilt:
        stores.semantic.rebuild_abstraction(m, excluding=to_delete)
    return DeleteReport(deleted=len(to_delete) - len(rebuilt), rebuilt=len(rebuilt))
