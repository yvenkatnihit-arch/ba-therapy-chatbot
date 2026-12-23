from app.config import Settings
from app.llm import LLM, FakeBackend
from eval.core import EvalContext
from eval.suites import memory as suite


def ctx():
    st = Settings(llm_fake=True)
    return EvalContext(settings=st, llm=LLM(st, backend=FakeBackend()))


def test_gold_shape():
    g = suite.load_gold()
    assert len(g["users"]) == 3 and all(len(u["sessions"]) == 3 for u in g["users"].values())
    assert 14 <= len(g["queries"]) <= 18
    ids = [m["id"] for u in g["users"].values() for s in u["sessions"] for m in s["messages"]]
    assert len(ids) == len(set(ids)) and all(e in ids for q in g["queries"] for e in q["expect"])


def test_memory_suite_offline_invariants():
    m = {x.name: x for x in suite.run(ctx())}
    assert m["cross_user_leakage"].value == 0 and m["crisis_retrieved"].value == 0
    assert m["tired_link_hit"].value == 1.0
    assert m["recall@3"].value >= 0.6 and 0 < m["mrr"].value <= 1 and m["recall@3"].n == 14
    assert m["relative_date_correct"].value >= 0.9 and m["relative_date_correct"].n >= 12
