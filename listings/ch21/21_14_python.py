Tool(name="lookup",
     description="Look up a customer.",
     schema={"type": "object",
             "properties": {"q": {"type": "string"},
                            "opts": {"type": "object"}}},
     handler=_lookup)
