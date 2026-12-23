"""Unit tests for the offensive-language word matcher (feature 019)."""

from __future__ import annotations

import pytest

from app.trademarks import content_filter
from app.trademarks.content_filter import is_offensive, normalise, screen_result


@pytest.fixture(autouse=True)
def _fresh_lists() -> None:
    content_filter.clear_cache()


def test_whole_word_is_flagged() -> None:
    assert is_offensive("bitch")
    assert is_offensive("What a Bitch!")


def test_abusive_word_in_a_phrase_is_flagged() -> None:
    assert is_offensive("Fuck Fentanyl")
    assert is_offensive("the best shit store, ever")


@pytest.mark.parametrize("text", ["Gandhi", "Class", "assess", "Scunthorpe", "cocktail", "superbitchbrand"])
def test_listed_word_inside_a_longer_word_is_not_flagged(text: str) -> None:
    assert not is_offensive(text)


def test_listed_inflections_are_flagged() -> None:
    assert is_offensive("fucking")
    assert is_offensive("shitty")
    assert is_offensive("bitches")
    assert is_offensive("wankers")


@pytest.mark.parametrize("text", ["f u c k", "f.u.c.k", "f-u-c-k", "F_U_C_K brand"])
def test_separated_letters_are_flagged(text: str) -> None:
    assert is_offensive(text)


@pytest.mark.parametrize("text", ["sh1t", "$hit", "b!tch", "d1ck", "@ss", "a55", "shit!"])
def test_look_alikes_are_flagged(text: str) -> None:
    assert is_offensive(text)


def test_plain_numbers_are_not_mapped() -> None:
    assert not is_offensive("455")
    assert not is_offensive("717 Main Street")


def test_accents_are_stripped() -> None:
    assert normalise("Fúck") == "fuck"
    assert is_offensive("Bïtch")


def test_hindi_and_hinglish_are_not_flagged() -> None:
    assert not is_offensive("यह चूतिया है")
    assert not is_offensive("भोसड़ी")
    assert not is_offensive("madarchod brand")
    assert not is_offensive("Bhenchod Traders")


def test_devanagari_marks_stay_inside_token() -> None:
    assert normalise("चूतिया") == "चूतिया"
    assert not is_offensive("गांधी")
    assert not is_offensive("लंडन")


def test_clean_text_is_not_flagged() -> None:
    assert not is_offensive("Aegis Legal Technologies Pvt Ltd")
    assert not is_offensive("नमस्ते दुनिया")
    assert not is_offensive("")
    assert not is_offensive("   ")


def test_screen_result_checks_title_snippet_and_url() -> None:
    assert not screen_result("Aegis", "A clean snippet", "https://example.com/aegis")
    assert screen_result("fuck brand", "clean", "https://example.com")
    assert screen_result("clean", "this is shit", "https://example.com")
    assert screen_result("clean", "clean", "https://example.com/the-bitch-store")
    assert screen_result("clean", "clean", "https://example.com/f.u.c.k")


def test_screen_result_handles_empty_values() -> None:
    assert not screen_result("", "", "")
    assert not screen_result(None, None, None)  # type: ignore[arg-type]


def test_cache_can_be_cleared() -> None:
    assert is_offensive("bitch")
    content_filter.clear_cache()
    assert is_offensive("bitch")


@pytest.mark.parametrize(
    "text",
    ["f*ck", "f**k", "fu_ck", "fu@ck", "fuuck", "fuuuck", "sh*t", "a$$hole", "#fuck", "Fuuuuuck you"],
)
def test_masked_and_stretched_spellings_are_flagged(text: str) -> None:
    assert is_offensive(text)


@pytest.mark.parametrize(
    "text",
    ["class", "assess", "grass", "bass", "Gandhi", "Assam", "Dickson", "cockpit", "Scunthorpe",
     "Randall", "Salary", "MC", "BC", "as", "rand", "sala", "a*", "***", "x*y"],
)
def test_legitimate_words_and_short_wildcards_are_not_flagged(text: str) -> None:
    assert not is_offensive(text)


def test_english_everyday_slang_word_is_flagged() -> None:
    assert is_offensive("nude")


def test_url_underscores_still_split_words() -> None:
    assert screen_result("clean", "clean", "https://example.com/the_bitch_store")
