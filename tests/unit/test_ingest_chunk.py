from app.ingest.chunk import (
    chunk_page,
    embed_text,
    find_headings,
    is_heading,
    is_worksheet,
    split_with_overlap,
)


def para(n, word="activity"):
    return " ".join(f"{word}{i}" for i in range(n)) + "."


def test_short_page_is_one_chunk_with_page_bound_id():
    chunks, carry = chunk_page("docx", 7, "Short page text about starting small.")
    assert len(chunks) == 1 and chunks[0].page == 7 and chunks[0].chunk_id == "docx-p7-0"
    assert chunks[0].content_type == "prose" and chunks[0].n_tokens >= 1
    assert carry is None


def test_long_page_splits_into_bounded_overlapping_chunks():
    text = "\n\n".join(para(60, f"w{k}x") for k in range(12))
    chunks, _ = chunk_page("docx", 3, text, target_tokens=100, overlap_tokens=15)
    assert len(chunks) > 3
    assert all(c.page == 3 for c in chunks)
    assert all(len(c.text) <= 100 * 4 for c in chunks)
    # consecutive chunks share some text
    shared = sum(1 for a, b in zip(chunks, chunks[1:], strict=False) if set(a.text.split()[-5:]) & set(b.text.split()))
    assert shared >= len(chunks) - 2
    # nothing is lost: every word of the page appears in some chunk
    assert set(text.split()) <= set(" ".join(c.text for c in chunks).split())


def test_split_never_exceeds_size_even_without_separators():
    pieces = split_with_overlap("x" * 1000, 300, 40)
    assert pieces and all(len(p) <= 300 for p in pieces)


def test_worksheet_page_stays_in_one_chunk():
    lines = "\n".join(["Activity recorder", "Date:"] + [f"Mon item {i}" for i in range(30)])
    chunks, _ = chunk_page("docx", 5, "Worksheet two\n\n" + lines, target_tokens=20, overlap_tokens=5)
    assert len(chunks) == 1 and chunks[0].content_type == "worksheet"


def test_is_worksheet_rejects_long_prose():
    assert not is_worksheet("A sentence of prose that is quite long indeed. " * 100, "Introduction")


def test_headings_detected_and_carried_across_pages():
    text = "STEP ONE Identifying Activities\n\nThe first step is to list what you do each day and week."
    assert find_headings(text)[0][1] == "STEP ONE Identifying Activities"
    c1, carry = chunk_page("d", 1, text)
    assert c1[0].heading == "STEP ONE Identifying Activities" and carry == "STEP ONE Identifying Activities"
    c2, carry2 = chunk_page("d", 2, "Body only, no heading on this page at all, just a sentence.", running_heading=carry)
    assert c2[0].heading == "STEP ONE Identifying Activities" and carry2 == carry


def test_heading_rules():
    assert is_heading("Start Simple") and is_heading("WORKSHEET ONE")
    assert not is_heading("This is a full sentence about things.")
    assert not is_heading("Thursday Friday Saturday Sunday")
    assert not is_heading("line one\nline two")


def test_embed_text_has_context_header():
    t = embed_text("Guide A", 12, "Start Simple", "Body.")
    assert t.splitlines()[0] == "Guide A, page 12, Start Simple" and t.endswith("Body.")
    assert embed_text("Guide A", 1, None, "Body.").startswith("Guide A, page 1\n")


def test_empty_page_gives_no_chunks():
    assert chunk_page("d", 1, "  \n ")[0] == []
