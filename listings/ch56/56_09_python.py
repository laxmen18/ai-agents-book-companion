# The reader has no credentials and no effectful tools.
finding = reader_agent.run(task="what is the price of X on this page",
                           tools=[browse_readonly],
                           capability=Capability.none())

# The actor never sees page text; it sees a typed finding.
if finding.confidence > 0.8:
    actor_agent.run(task=..., facts=[finding.as_typed_fact()],
                    tools=[purchase], capability=user_capability)
