"""Gemini error codes map to kinds the pipeline can act on (retry, fail safe, tell the owner)."""
import pytest

from app.llm import GeminiBackend


class _Err(Exception):
    def __init__(self, code):
        super().__init__("x")
        self.code = code


@pytest.mark.parametrize("code,kind", [(429, "rate_limit"), (401, "auth"), (403, "auth"), (402, "billing"),
                                       (500, "server"), (503, "server"), (400, "unknown")])
def test_error_codes_map_to_kinds(code, kind):
    assert GeminiBackend._kind(_Err(code)) == kind
