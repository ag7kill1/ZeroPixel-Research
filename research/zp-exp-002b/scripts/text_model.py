"""Optional text-only bridge. The experiment runner never calls a model."""

import json
from dataclasses import dataclass

from masking import FIELDS, encode


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float | None = None


def run_trial(question, session, model, *, max_calls=4):
    """Call an explicitly supplied adapter with text; return its real transcript.

    model receives (role, content) pairs and returns Reply. Run the adapter in
    its own environment if it must be isolated from the raw capture.
    """
    messages = [
        ("system", "Use only the observations below. Reply in JSON with op=answer and your "
         "answer and confidence, op=insufficient with the missing signal, op=recover with "
         "refs and fields, or op=fallback for the full permitted snapshot. "
         "A missing marker is no evidence of the value. Attribute keys: " + ", ".join(FIELDS)),
        ("user", question),
        ("tool", encode(session.initial())),
    ]
    responses = []
    for _ in range(max_calls):
        reply = model(tuple(messages))
        responses.append(reply)
        messages.append(("assistant", reply.text))
        try:
            request = json.loads(reply.text)
            if not isinstance(request, dict):
                raise ValueError("Expected object")
            op = request.get("op")
            if op in ("answer", "insufficient"):
                break
            if op == "recover":
                observation = session.recover(request.get("refs"), request.get("fields"))
            elif op == "fallback":
                observation = session.fallback()
            else:
                raise ValueError("Unknown operation")
            messages.append(("tool", encode(observation)))
        except (ValueError, TypeError):
            messages.append(("tool", '{"error":"invalid_request"}'))
    return {"messages": messages, "replies": responses}
