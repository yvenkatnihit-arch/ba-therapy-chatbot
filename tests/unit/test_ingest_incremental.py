"""Incremental indexing and the index build record (D49), on synthetic PDFs made in the test (no real documents,
no API). After every scenario the three stores must agree: SQLite chunks = FTS rows = Chroma ids."""
import pymupdf
import pytest
import yaml

from app import db, vectorstore
from app.config import load_settings
from app.ingest import index_state
from app.ingest import run as ingest_run
from app.ingest.run import check, ingest

BODY = ("Behavioural activation means planning small pleasant activities each day and noticing the effect "
        "on mood. Start with one easy step, such as a short walk, and write down how you felt afterwards.")


def _pdf(path, page3=BODY.replace("walk", "stroll")):
    doc = pymupdf.open()
    for n, text in enumerate(["Cover page text that is long enough to keep.", BODY, page3, BODY + " " + BODY], 1):
        page = doc.new_page(width=595, height=842)
        y, line = 90.0, ""
        for w in (f"PAGE {n} " + text).split():
            if len(line) + len(w) > 85:
                page.insert_text((60, y), line, fontsize=10)
                y, line = y + 13, ""
            line += w + " "
        page.insert_text((60, y), line, fontsize=10)
    doc.save(str(path))
    doc.close()


def _spec(doc_id, file, pages=(1, 4)):
    return dict(doc_id=doc_id, file=file, label=f"Guide {doc_id}", source_url="https://example.test/x.pdf",
                include_pages=[list(pages)], doc_group="core", audience="self_help")


@pytest.fixture()
def corpus(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    _pdf(raw / "a.pdf")
    _pdf(raw / "b.pdf")
    manifest = tmp_path / "manifest.yaml"
    monkeypatch.setenv("RAW_DOCS_DIR", str(raw))
    monkeypatch.setenv("LLM_FAKE", "1")

    def write(*specs):
        manifest.write_text(yaml.safe_dump({"version": 1, "docs": list(specs)}), encoding="utf-8")
    write(_spec("a", "a.pdf"), _spec("b", "b.pdf"))
    embedded: list[int] = []
    real = ingest_run.embed_records
    monkeypatch.setattr(ingest_run, "embed_records", lambda recs, *a, **k: embedded.append(len(recs)) or real(recs, *a, **k))
    return tmp_path, raw, manifest, write, embedded


def _state(dbp):
    conn = db.connect(dbp)
    chunks = {r["chunk_id"]: r["text_hash"] for r in conn.execute("SELECT chunk_id, text_hash FROM ba_chunks")}
    fts = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks_fts")}
    vecs = vectorstore.store_for(conn).ba_ids()
    problems = index_state.check_index(conn, load_settings())
    conn.close()
    return chunks, fts, vecs, problems


def _consistent(dbp):
    chunks, fts, vecs, problems = _state(dbp)
    assert set(chunks) == fts == vecs and not problems, problems      # no safety-flagged text in this corpus
    return chunks


def test_unchanged_corpus_is_skipped_without_reading_or_embedding(corpus, monkeypatch):
    tmp, _, manifest, _, embedded = corpus
    dbp = tmp / "app.db"
    first = ingest(db_path=str(dbp), manifest_path=str(manifest))
    before = _consistent(dbp)
    assert sum(r.written for r in first) == len(before) and sum(embedded) == len(before)
    monkeypatch.setattr(ingest_run, "load_clean_pages", lambda *a: pytest.fail("an unchanged PDF was re-read"))
    embedded.clear()
    again = ingest(db_path=str(dbp), manifest_path=str(manifest))
    assert all(r.skipped for r in again) and sum(r.written for r in again) == 0 and embedded == []
    assert _consistent(dbp) == before


def test_editing_one_page_rewrites_only_that_pages_chunks(corpus):
    tmp, raw, manifest, _, embedded = corpus
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    before = _consistent(dbp)
    _pdf(raw / "a.pdf", page3="Activity scheduling: choose one task, set a time, and rate mastery and pleasure.")
    embedded.clear()
    reps = {r.doc_id: r for r in ingest(db_path=str(dbp), manifest_path=str(manifest))}
    after = _consistent(dbp)
    changed = {c for c in after if after[c] != before.get(c)}
    assert changed and all(c.startswith("a-p3-") for c in changed)    # only page 3 of document a
    assert reps["b"].skipped and not reps["a"].skipped
    assert reps["a"].written == len(changed) and sum(embedded) == len(changed)
    assert reps["a"].unchanged == sum(1 for c in after if c.startswith("a-")) - len(changed)
    assert {c: h for c, h in after.items() if not c.startswith("a-p3-")} == \
           {c: h for c, h in before.items() if not c.startswith("a-p3-")}   # citations elsewhere are stable


def test_shrinking_include_pages_removes_exactly_those_chunks(corpus):
    tmp, _, manifest, write, _ = corpus
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    before = _consistent(dbp)
    write(_spec("a", "a.pdf", pages=(1, 3)), _spec("b", "b.pdf"))
    reps = {r.doc_id: r for r in ingest(db_path=str(dbp), manifest_path=str(manifest))}
    after = _consistent(dbp)
    assert set(before) - set(after) == {c for c in before if c.startswith("a-p4-")}
    assert reps["a"].removed == len(set(before) - set(after)) and reps["a"].written == 0


def test_a_document_leaving_the_manifest_leaves_no_trace(corpus):
    tmp, _, manifest, write, _ = corpus
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    write(_spec("a", "a.pdf"))
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    after = _consistent(dbp)                                          # vectors of b are gone too (old bug)
    assert after and not any(c.startswith("b-") for c in after)
    conn = db.connect(dbp)
    assert [r[0] for r in conn.execute("SELECT doc_id FROM ba_index_docs")] == ["a"]


def test_a_settings_change_reindexes_and_a_lost_vector_is_restored(corpus, monkeypatch):
    tmp, _, manifest, _, embedded = corpus
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    n = len(_consistent(dbp))
    monkeypatch.setenv("CHUNK_OVERLAP", "10")                         # chunking settings are in the fingerprint
    assert not any(r.skipped for r in ingest(db_path=str(dbp), manifest_path=str(manifest)))
    _consistent(dbp)
    monkeypatch.delenv("CHUNK_OVERLAP")
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    conn = db.connect(dbp)
    lost = sorted(vectorstore.store_for(conn).ba_ids())[0]
    vectorstore.store_for(conn).ba_replace([], [], [], drop_ids=[lost])
    assert any("vector store differs" in p for p in index_state.check_index(conn, load_settings()))
    conn.close()
    embedded.clear()
    reps = ingest(db_path=str(dbp), manifest_path=str(manifest), force=True)
    assert sum(r.written for r in reps) == 1 and sum(embedded) == 1   # only the lost vector is re-made
    assert len(_consistent(dbp)) == n


def test_check_reports_model_mismatch_and_legacy_builds(corpus, monkeypatch):
    tmp, _, manifest, _, _ = corpus
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    assert check(str(dbp)) == []
    monkeypatch.setenv("EMBEDDING_MODEL", "some-other-embedding")
    assert any("EMBEDDING_MODEL is some-other-embedding" in p for p in check(str(dbp)))
    monkeypatch.delenv("EMBEDDING_MODEL")
    conn = db.connect(dbp)
    with conn:
        conn.execute("DELETE FROM ba_index_docs")                     # a database built before D49
    conn.close()
    assert any("no index record" in p for p in check(str(dbp)))
    assert ingest_run.main(["--check", "--db", str(dbp)]) == 1
