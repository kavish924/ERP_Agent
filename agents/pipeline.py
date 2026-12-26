"""The fixed pipeline (AGENT_MODE=pipeline): extract, run every check, then post or send
to review, decided in code. Gemini reads the invoice image and makes no other call.

It produces the same tool_call / tool_result steps as the agent, so the decision
record, the live trace in the UI and the eval read both modes the same way."""

from collections.abc import Awaitable, Callable

from . import adk_tools

Step = dict
OnStep = Callable[[Step], Awaitable[None]] | None


def _review_reason(assessment: dict) -> str:
    parts = list(assessment.get("risk_flags") or [])
    parts += [f"validation: {e}" for e in assessment.get("validation_errors") or []]
    parts += [f"match: {m}" for m in assessment.get("mismatches") or []]
    return (
        "Automatic checks flagged: " + "; ".join(dict.fromkeys(parts))
        if parts
        else "Automatic checks flagged it"
    )


async def run(image_path: str, call_tool: Callable, on_step: OnStep, trace: list[Step]) -> str:
    """call_tool(fn, *args) runs one tool off the event loop and returns its result."""

    async def step(name: str, fn, **args) -> dict:
        call = {"type": "tool_call", "name": name, "args": args}
        trace.append(call)
        if on_step is not None:
            await on_step(call)
        try:
            result = await call_tool(fn, *args.values())
        except PermissionError as exc:
            result = {"error": str(exc)}
        done = {"type": "tool_result", "name": name, "result": result}
        trace.append(done)
        if on_step is not None:
            await on_step(done)
        return result

    assessment = await step("assess_risk", adk_tools.assess_risk, image_path=image_path)
    if assessment.get("can_auto_process"):
        posted = await step("tool_post_to_erp", adk_tools.tool_post_to_erp, image_path=image_path)
        if posted.get("erp_id"):
            return f"Posted to the ERP as {posted['erp_id']}."
        assessment = {**assessment, "risk_flags": [*(assessment.get("risk_flags") or []), "post refused"]}
    review = await step(
        "create_human_review_task",
        adk_tools.create_human_review_task,
        image_path=image_path,
        reason=_review_reason(assessment),
    )
    return f"Sent to review as {review.get('task_id')}."
