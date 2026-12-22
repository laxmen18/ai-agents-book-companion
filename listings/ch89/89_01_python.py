from agents import Agent, Runner, function_tool

@function_tool
def get_order(order_id: str) -> dict:
    """Look up an order by id. Returns status, items and shipment."""
    return orders_api.get(order_id)

support = Agent(name="Support",
                instructions=SUPPORT_INSTRUCTIONS,
                tools=[get_order])

result = Runner.run_sync(support, "Where is order O-77120?")
print(result.final_output)
