#!/usr/bin/env python3
"""ZP-EXP-003B: model adapter placeholder (P2 not executed).

The correction protocol requires a real, resettable LLM session with recorded input,
output and usage before P2 can run. This environment has no authorised model
credentials, so nothing here calls a model: the adapter only documents the interface
and refuses explicitly, so that a future run cannot silently pretend to be measured.

Usage sketch (when a model becomes available):
    adapter = ModelAdapter(base_url=..., model=..., api_key_env='...')
    out = adapter.complete(messages, tools=...)   # returns text + usage
    recorder.log(out.usage)                        # tokens or null, never invented
"""
import os


class ModelUnavailable(RuntimeError):
    pass


class ModelAdapter:
    """Minimal, explicit interface. No network calls are made in this build."""

    def __init__(self, base_url=None, model=None, api_key_env='OPENAI_API_KEY'):
        self.base_url = base_url
        self.model = model
        self.api_key_env = api_key_env
        self.available = bool(base_url and model and os.environ.get(api_key_env))
        if not self.available:
            raise ModelUnavailable(
                'no authorised model session: set base_url/model and the API key env var, '
                'or run P2 from an environment that provides them')

    def complete(self, messages, tools=None, temperature=0.0, seed=None):
        """Return {'text': str, 'usage': {input_tokens, output_tokens} | None, 'calls': int}.

        `usage` must come from the provider; if the provider does not return it,
        report None and record byte lengths instead. Never fabricate token counts.
        """
        raise ModelUnavailable('adapter is a placeholder; no transport is implemented')

    def reset(self):
        """Start a fresh conversation context (P2 comparability requirement)."""
        raise ModelUnavailable('adapter is a placeholder')


if __name__ == '__main__':
    try:
        ModelAdapter()
    except ModelUnavailable as exc:
        print('P2 status: NOT RUN -', exc)
