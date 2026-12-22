from opentelemetry import trace
tracer = trace.get_tracer("agent.runtime")

def traced_model_call(gateway, request, step: int):
    with tracer.start_as_current_span("chat " + request.model) as sp:
        sp.set_attribute("gen_ai.operation.name", "chat")
        sp.set_attribute("gen_ai.request.model", request.model)
        sp.set_attribute("agent.step", step)                 # ours, not the convention's
        resp = gateway.complete(request)
        sp.set_attribute("gen_ai.response.model", resp.model)
        sp.set_attribute("gen_ai.usage.input_tokens", resp.usage.input)
        sp.set_attribute("gen_ai.usage.output_tokens", resp.usage.output)
        sp.set_attribute("gen_ai.response.finish_reasons", [resp.stop_reason])
        return resp
