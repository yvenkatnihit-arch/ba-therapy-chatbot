"""End-to-end ingest of a tiny synthetic PDF generated in the test (no real documents, no API)."""
import pymupdf
import pytest
import yaml

from app import db, vectorstore
from app.ingest.run import ingest

HEADER = "Test Guide to Activity 2026"
BODY = ("Behavioural activation means planning small pleasant activities each day and noticing the effect "
        "on mood. Start with one easy step, such as a short walk, and write down how you felt afterwards.")


def _make_pdf(path):
    doc = pymupdf.open()
    plans = {
        1: ["COVER PAGE", "Credits and acknowledgements for this synthetic guide."],
        2: ["STEP ONE Track Activities", BODY],
        3: ["STEP TWO Plan Activities", BODY.replace("walk", "stroll")],
        4: ["WARNING", "If you ever think about suicide please tell a clinician straight away today."],
        5: ["Long page"] + [f"Paragraph {i}: " + BODY * 2 for i in range(6)],
        6: ["REFERENCES", "A list of citations that should stay out of the index entirely."],
    }
    for n in range(1, 7):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 30), HEADER, fontsize=9)          # running header, top zone
        page.insert_text((290, 820), str(n), fontsize=9)         # page number, bottom zone
        y = 90.0
        for text in plans[n]:
            words, line = text.split(), ""
            for w in words:                                      # naive wrap at ~85 chars
                if len(line) + len(w) > 85:
                    page.insert_text((60, y), line, fontsize=10)
                    y += 13
                    line = ""
                line += w + " "
            if line:
                page.insert_text((60, y), line, fontsize=10)
                y += 20
    doc.save(str(path))
    doc.close()


@pytest.fixture()
def synthetic(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    _make_pdf(raw / "synthetic.pdf")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(yaml.safe_dump({"version": 1, "docs": [dict(
        doc_id="synth", file="synthetic.pdf", label="Synthetic Guide", source_url="https://example.test/x.pdf",
        include_pages=[[2, 5]], doc_group="core", audience="self_help", is_case_example=False,
        case_example_pages=[[3, 3]])]}), encoding="utf-8")
    monkeypatch.setenv("RAW_DOCS_DIR", str(raw))
    monkeypatch.setenv("LLM_FAKE", "1")
    return tmp_path, manifest


def _rows(conn):
    return conn.execute("SELECT * FROM ba_chunks ORDER BY page, chunk_id").fetchall()


def test_ingest_builds_chunks_fts_and_vectors(synthetic):
    tmp, manifest = synthetic
    dbp = tmp / "app.db"
    reports = ingest(db_path=str(dbp), manifest_path=str(manifest))
    conn = db.connect(dbp)
    rows = _rows(conn)
    assert reports[0].pages_indexed == 4
    assert {r["page"] for r in rows} == {2, 3, 4, 5}                 # 1-based PDF index; pages 1 and 6 excluded
    assert all(r["doc_id"] == "synth" and r["doc_label"] == "Synthetic Guide" for r in rows)
    assert not any(HEADER in r["text"] for r in rows)                 # running header removed
    assert sum(1 for r in rows if r["page"] == 5) >= 2                # long page splits, never across pages
    assert all(r["embed_text"].startswith("Synthetic Guide, page %d" % r["page"]) for r in rows)
    flagged = [r for r in rows if r["safety_flag"]]
    assert [r["page"] for r in flagged] == [4]
    assert flagged[0]["embed_model"] is None
    ok = [r for r in rows if not r["safety_flag"]]
    assert all(r["embed_model"] for r in ok)
    store = vectorstore.store_for(conn)
    assert store.ba_ids() == {r["chunk_id"] for r in ok}               # vectors live in Chroma, flagged chunks have none
    assert all(len(v) == 768 for v in store.ba_get([r["chunk_id"] for r in ok]).values())
    assert {r["is_case_example"] for r in rows if r["page"] == 3} == {1}
    assert {r["is_case_example"] for r in rows if r["page"] == 2} == {0}
    fts_ids = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks_fts")}
    assert fts_ids == {r["chunk_id"] for r in ok}                     # flagged chunks are not searchable
    assert any(r["section_heading"] == "STEP ONE Track Activities" for r in rows)


def test_ingest_is_idempotent_and_limit_docs_only_touches_its_docs(synthetic):
    tmp, manifest = synthetic
    dbp = tmp / "app.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    n1 = len(_rows(db.connect(dbp)))
    ingest(db_path=str(dbp), manifest_path=str(manifest))
    ingest(db_path=str(dbp), manifest_path=str(manifest), limit_docs=1)
    conn = db.connect(dbp)
    assert len(_rows(conn)) == n1
    assert conn.execute("SELECT COUNT(*) FROM ba_chunks_fts").fetchone()[0] == n1 - 1


def test_all_pages_flag_ignores_the_manifest_filter(synthetic):
    tmp, manifest = synthetic
    dbp = tmp / "all.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest), all_pages=True)
    assert {r["page"] for r in _rows(db.connect(dbp))} == {1, 2, 3, 4, 5, 6}


def test_no_embed_mode_stores_text_without_vectors(synthetic):
    tmp, manifest = synthetic
    dbp = tmp / "noemb.db"
    ingest(db_path=str(dbp), manifest_path=str(manifest), embed=False)
    assert all(r["embed_model"] is None for r in _rows(db.connect(dbp)))
    assert vectorstore.store_for(db.connect(dbp)).ba_count() == 0
