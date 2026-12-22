Tool(name="related_entities",
     description="Follow typed relationships from an entity. Use when the "
                 "question is about how things connect rather than what a "
                 "document says.",
     schema={"entity_id": str, "relation": Enum[...], "max_hops": int},
     effect=Effect.READ)
