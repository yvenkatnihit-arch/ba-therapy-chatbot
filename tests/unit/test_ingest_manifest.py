import pytest
import yaml

from app.ingest.manifest import DOC_GROUPS, ManifestError, load_manifest


def test_real_manifest_is_valid_and_complete():
    specs = load_manifest()
    assert len(specs) == 16
    assert len({s.doc_id for s in specs}) == 16
    for s in specs:
        assert s.source_url.startswith("https://")
        assert s.doc_group in DOC_GROUPS
        pages = s.included_pages()
        assert pages and pages[0] >= 1
        assert pages == sorted(set(pages))
    # the two BAcPAc stories are whole-document case examples, everything else only by page range
    assert {s.doc_id for s in specs if s.is_case_example} == {"bacpac_jane", "cisss_mark"}


def test_included_and_case_pages():
    spec = next(s for s in load_manifest() if s.doc_id == "flinders_ba")
    assert spec.is_included(8) and not spec.is_included(30)       # identical blank planners 30-39 are out
    assert spec.is_case_page(12) and not spec.is_case_page(16)


def _write(tmp_path, docs):
    p = tmp_path / "m.yaml"
    p.write_text(yaml.safe_dump({"version": 1, "docs": docs}), encoding="utf-8")
    return p


def _doc(**kw):
    base = dict(doc_id="d1", file="a.pdf", label="A", source_url="https://x.test/a.pdf",
                include_pages=[[1, 3]], doc_group="core", audience="self_help")
    base.update(kw)
    return base


@pytest.mark.parametrize("bad", [
    dict(include_pages=[[3, 1]]), dict(include_pages=[[0, 2]]), dict(include_pages=[[1]]),
    dict(doc_group="other"), dict(audience="nobody"), dict(label=""), dict(include_pages=[]),
])
def test_bad_entries_rejected(tmp_path, bad):
    with pytest.raises(ManifestError):
        load_manifest(_write(tmp_path, [_doc(**bad)]))


def test_duplicate_ids_rejected(tmp_path):
    with pytest.raises(ManifestError):
        load_manifest(_write(tmp_path, [_doc(), _doc()]))
