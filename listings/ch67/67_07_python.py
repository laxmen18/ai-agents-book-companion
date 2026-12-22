def tool_metrics(traces: list[RunTrace], labels: CallLabels) -> ToolMetrics:
    calls = [c for tr in traces for c in tr.tool_calls]
    selected_ok = [c for c in calls if labels.right_tool(c)]
    valid = [c for c in selected_ok if c.schema_valid and labels.args_ok(c)]
    succeeded = [c for c in valid if not c.error]
    return ToolMetrics(
        selection_accuracy=len(selected_ok) / len(calls),
        argument_validity=len(valid) / max(len(selected_ok), 1),
        call_success=len(succeeded) / max(len(valid), 1),
        useful_per_success=mean(tr.useful_calls() for tr in traces if tr.success))
