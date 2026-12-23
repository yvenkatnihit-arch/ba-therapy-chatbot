from app.ingest.clean import (
    clean_document,
    find_repeated_signatures,
    join_broken_word,
    nfkc,
    noise_share,
    nonletter_ratio,
    reflow,
    signature,
)
from app.ingest.extract import Block, RawPage

H = 800.0


def page(n, *blocks):
    return RawPage(page=n, height=H, blocks=tuple(Block(t, y, y + 10) for t, y in blocks))


def test_nfkc_fixes_ligatures_and_strips_control_chars():
    assert nfkc("di\ufb03cult \ufb01rst\u00a0step\u200b") == "difficult first step"


def test_signature_ignores_digits_and_case():
    assert signature("Therapist Manual 84") == signature("THERAPIST manual  127")


def test_repeated_header_footer_removed_but_body_kept():
    pages = [page(i, ("Course Title 2013 Page %d" % i, 10), ("Body text of page %d is unique and long enough." % i, 300),
                  ("%d" % i, 780)) for i in range(1, 11)]
    assert signature("Course Title 2013 Page 1") in find_repeated_signatures(pages)
    out = clean_document(pages)
    assert "Course Title" not in out[3].text
    assert "unique and long enough" in out[3].text


def test_alternating_headers_are_detected():
    pages = [page(i, ("EVEN HEADER" if i % 2 == 0 else "Chapter %d: Odd" % i, 10), ("Body %d words here." % i, 300))
             for i in range(1, 21)]
    reps = find_repeated_signatures(pages)
    assert "even header" in reps


def test_tiny_documents_never_lose_lines_to_header_detection():
    pages = [page(1, ("Same line", 10), ("text one", 300)), page(2, ("Same line", 10), ("text two", 300))]
    assert find_repeated_signatures(pages) == set()


def test_body_line_in_the_middle_is_not_treated_as_header():
    pages = [page(i, ("Repeated mid-page sentence", 400), ("Unique %d text for the page." % i, 300)) for i in range(1, 11)]
    assert find_repeated_signatures(pages) == set()


def test_non_letter_lines_are_dropped_and_noise_falls():
    p = page(1, ("17", 10), ("___ ___ ___", 50), ("$%&7", 90), ("Real sentence about activities.", 300))
    raw_noise = noise_share(p.text)
    cleaned = clean_document([p])[0]
    assert cleaned.text == "Real sentence about activities."
    assert cleaned.clean_noise < raw_noise
    assert nonletter_ratio("12 34") == 1.0 and nonletter_ratio("ab 12") == 0.5


def test_fill_in_blanks_keep_the_label():
    p = page(1, ("Goal/Value: ______________________", 300))
    assert clean_document([p])[0].text == "Goal/Value:"


def test_dehyphenate_joins_broken_words_but_keeps_real_compounds():
    assert join_broken_word("many indi-", "viduals can", set()) == "many individuals can"
    assert join_broken_word("a low-", "intensity plan", {"low-intensity"}) == "a low-intensity plan"
    assert join_broken_word("complete sentence.", "next", set()) is None
    assert join_broken_word("trailing -", "dash", set()) is None


def test_reflow_joins_wrapped_lines_and_keeps_list_items():
    lines = ["Behavioural activation is a simple method that helps you", "get moving again.", "1. Track what you do",
             "2. Plan one thing"]
    out = reflow(lines).split("\n")
    assert out[0].endswith("get moving again.")
    assert out[1:] == ["1. Track what you do", "2. Plan one thing"]


def test_whitespace_is_normalised():
    p = page(1, ("Too    many \t spaces   here.", 300))
    assert clean_document([p])[0].text == "Too many spaces here."
