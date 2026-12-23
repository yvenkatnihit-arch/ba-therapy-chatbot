"""Gemini backend that really batches embeddings.

`gemini-embedding-2` treats a plain list of strings as ONE multimodal input and returns a single vector for the
whole list, so `GeminiBackend.embed` (app/llm.py) can only embed one text per request. Wrapping every text in its
own `Content` returns one vector per text, which makes ingestion ~30x cheaper in requests (measured 2026-12-23).
The task_type argument is accepted but ignored by this model (document and query vectors for the same text are
identical), so the context header in `embed_text` is what differentiates documents.
"""
from __future__ import annotations

from ..llm import GeminiBackend, LLMError


class BatchedGeminiBackend(GeminiBackend):
    def embed(self, *, model, texts, task, dim):
        from google.genai import types

        contents = [types.Content(parts=[types.Part(text=t)]) for t in texts]
        try:
            r = self._client.models.embed_content(
                model=model, contents=contents,
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=dim))
        except Exception as e:  # noqa: BLE001
            raise LLMError(self._kind(e)) from None
        vecs = [list(e.values) for e in r.embeddings]
        if len(vecs) != len(texts):
            raise LLMError("bad_output")
        return vecs
