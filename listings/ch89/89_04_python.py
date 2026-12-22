from semantic_kernel.filters import FilterTypes, FunctionInvocationContext
from semantic_kernel.functions import FunctionResult

def policy_filter(policy: PolicyEngine, audit: Audit):
    async def on_function_invocation(context: FunctionInvocationContext, next) -> None:
        call = ToolCall(context.function.name, dict(context.arguments))
        decision = policy.evaluate(call, run_context_from(context))
        audit.record(call, decision)
        if decision.kind == "deny":                    # the function does not run
            context.result = FunctionResult(function=context.function.metadata,
                                            value=model_error(decision))
            return
        if decision.kind == "approve":
            context.result = FunctionResult(function=context.function.metadata,
                                            value=await request_approval(call, decision))
            return
        await next(context)                            # allowed: run the function
    return on_function_invocation

kernel.add_filter(FilterTypes.FUNCTION_INVOCATION, policy_filter(policy, audit))
