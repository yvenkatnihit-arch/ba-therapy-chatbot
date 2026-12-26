import os

import pytest

os.environ["LLM_FAKE"] = "1"

from app import db
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend


@pytest.fixture(autouse=True)
def _release_vector_stores():
    """Every test's temporary Chroma stores are closed afterwards (file handles would pile up across the suite)."""
    yield
    from app import vectorstore
    vectorstore.close_all()


@pytest.fixture()
def settings():
    return Settings(llm_fake=True, log_hmac_salt="test-salt")


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    db.init_schema(c)
    yield c
    c.close()


@pytest.fixture()
def clock():
    return Clock("2026-12-10")


@pytest.fixture()
def fake_llm(settings, clock):
    return LLM(settings, backend=FakeBackend(), clock=clock)
