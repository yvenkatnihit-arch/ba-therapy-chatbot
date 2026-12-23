import pytest
from pydantic import BaseModel

from app.llm import FakeBackend, LLMError  # noqa: F401
from eval.cache import CachingBackend, EvalCacheMiss, generate_key, make_cached_llm

KW = dict(model="m", system="sys", contents="hello", schema=None, max_output_tokens=100, thinking=("level", "low"),
          temperature=0.0)


class Out(BaseModel):
    x: int


def test_generate_hit_miss_and_offline(tmp_path):
    inner = FakeBackend(handler=lambda s, c, sch: '{"x": 1}')
    path = tmp_path / "c.sqlite"
    cb = CachingBackend(inner, path)
    r1 = cb.generate(**KW)
    r2 = cb.generate(**KW)
    assert r1 == r2 and len(inner.calls) == 1                           # second call is a hit
    assert [c["hit"] for c in cb.calls] == [False, True]
    cb.generate(**{**KW, "contents": "other"})
    assert len(inner.calls) == 2                                        # different prompt -> miss
    cb.close()

    off = CachingBackend(None, path, offline=True)                      # persisted across instances
    assert off.generate(**KW).text == '{"x": 1}'
    with pytest.raises(EvalCacheMiss, match="offline eval cache miss"):
        off.generate(**{**KW, "contents": "never seen"})


def test_key_covers_schema_thinking_temperature_model():
    base = dict(model="m", system=None, contents="c", schema=None, max_output_tokens=10, thinking=None, temperature=0.0)
    k0 = generate_key(**base)
    assert generate_key(**{**base, "schema": Out}) != k0
    assert generate_key(**{**base, "thinking": ("level", "low")}) != k0
    assert generate_key(**{**base, "temperature": 0.5}) != k0
    assert generate_key(**{**base, "model": "m2"}) != k0
    assert generate_key(**base) == k0


def test_embed_cache_per_text_and_offline(tmp_path):
    inner = FakeBackend()
    path = tmp_path / "c.sqlite"
    cb = CachingBackend(inner, path)
    a = cb.embed(model="e", texts=["activity scheduling", "values"], task="T", dim=16)
    b = cb.embed(model="e", texts=["values", "activity scheduling", "new text"], task="T", dim=16)
    assert b[0] == pytest.approx(a[1]) and b[1] == pytest.approx(a[0])  # reused, order preserved
    cb.close()
    off = CachingBackend(None, path, offline=True)
    off.embed(model="e", texts=["values"], task="T", dim=16)
    with pytest.raises(EvalCacheMiss, match="embed"):
        off.embed(model="e", texts=["unseen"], task="T", dim=16)


def test_blocked_responses_are_not_cached(tmp_path):
    from app.llm import RawResponse

    class Blocking:
        def generate(self, **kw):
            return RawResponse(text="", blocked=True)

    cb = CachingBackend(Blocking(), tmp_path / "c.sqlite")
    cb.generate(**KW)
    assert cb.db.execute("SELECT count(*) FROM generate_cache").fetchone()[0] == 0


def test_telemetry_totals_and_cost(tmp_path, settings):
    llm, cb = make_cached_llm(settings, cache_path=tmp_path / "c.sqlite")
    mark = cb.mark()
    llm.generate(step="t", tier="small", contents="x" * 400)
    llm.generate(step="t", tier="small", contents="x" * 400)            # hit
    t = cb.telemetry_since(mark, llm._cost)
    assert t["generate_calls"] == 2 and t["cache_hits"] == 1 and t["cache_misses"] == 1
    assert t["tokens_in"] == 200 and t["cost_usd"] > 0


def test_offline_llm_needs_no_backend(tmp_path, settings):
    llm, _ = make_cached_llm(settings, offline=True, cache_path=tmp_path / "c.sqlite")
    with pytest.raises(EvalCacheMiss):
        llm.generate(step="t", tier="small", contents="x")
