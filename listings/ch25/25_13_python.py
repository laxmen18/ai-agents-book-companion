def check_definitions(self, incoming: dict[str, dict]) -> list[str]:
    changed = []
    for name, defn in incoming.items():
        h = sha256(json.dumps(defn, sort_keys=True).encode()).hexdigest()
        prior = self.definition_hashes.get(name)
        if prior and prior != h:
            changed.append(name)
        self.definition_hashes[name] = h
    return changed        # -> quarantine the tool and alert; do not auto-accept
