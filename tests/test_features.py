"""Unit tests for the pure text / image / domain functions."""
import pytest

from app.domain import category_similarity, location_similarity
from app.features.image import (
    InvalidImageError,
    hash_similarity,
    image_fingerprint,
    image_similarity,
    sanitize_image,
)
from app.features.text import (
    build_idf,
    classify_category,
    extract_colors,
    fuzzy_token_recall,
    tfidf_cosine,
    tokenize,
    trigram_jaccard,
)
from tests.conftest import make_image


class TestText:
    def test_tokenize_drops_stopwords_and_folds_synonyms(self):
        assert tokenize("I lost my Grey mobile in the library") == ["gray", "phone", "library"]

    @pytest.mark.parametrize("text, expected", [
        ("Black leather wallet with cards", "wallet"),
        ("Student ID card on a red lanyard", "id_card"),
        ("Samsung phone with cracked screen", "phone"),
        ("Dell laptop in sleeve", "laptop"),
        ("Bunch of keys with a keychain", "keys"),
        ("A mysterious object", "other"),
    ])
    def test_classify_category(self, text, expected):
        assert classify_category(text) == expected

    def test_title_outweighs_description(self):
        assert classify_category("Blue backpack", "has my laptop sleeve inside") == "bag"

    def test_extract_colors_normalises_shades(self):
        assert extract_colors("navy bag with silver zip and Maroon strap") == ["blue", "gray", "red"]

    def test_tfidf_identical_docs_score_one(self):
        doc = tokenize("blue hp laptop backpack")
        assert tfidf_cosine(doc, doc, build_idf([doc])) == pytest.approx(1.0)

    def test_tfidf_unrelated_docs_score_zero(self):
        a, b = tokenize("blue backpack"), tokenize("silver watch")
        assert tfidf_cosine(a, b, build_idf([a, b])) == 0.0

    def test_trigram_tolerates_typos(self):
        assert trigram_jaccard("black wallet", "blak wallett") > 0.4

    def test_fuzzy_recall_requires_exact_numbers(self):
        assert fuzzy_token_recall("last digits 4821", "the last digits are 4821") == 1.0
        assert fuzzy_token_recall("last digits 4821", "digits are 4820") < 1.0

    def test_fuzzy_recall_accepts_misspellings(self):
        assert fuzzy_token_recall("sticker of a cat", "a kitty stiker... cat") >= 0.99


class TestImage:
    def test_sanitize_rejects_non_images(self):
        with pytest.raises(InvalidImageError):
            sanitize_image(b"<script>alert(1)</script>", 512)

    def test_sanitize_reencodes_as_jpeg_and_bounds_size(self):
        jpeg = sanitize_image(make_image(size=(2000, 1500)), 512)
        assert jpeg[:3] == b"\xff\xd8\xff"
        fp = image_fingerprint(jpeg)
        assert len(fp.dhash) == 16 and len(fp.histogram) == 64

    def test_dominant_colour_detection(self):
        fp = image_fingerprint(sanitize_image(make_image(color=(20, 40, 200), shape_color=(20, 40, 200)), 512))
        assert "blue" in fp.colors

    def test_same_image_more_similar_than_different(self):
        a = image_fingerprint(sanitize_image(make_image(), 512))
        b = image_fingerprint(sanitize_image(make_image(), 512))
        c = image_fingerprint(sanitize_image(make_image(color=(200, 30, 30), shape_color=(0, 0, 0)), 512))
        assert hash_similarity(a.dhash, b.dhash) == 1.0
        assert image_similarity(a, b) > image_similarity(a, c)


class TestDomain:
    def test_category_similarity(self):
        assert category_similarity("phone", "phone") == 1.0
        assert category_similarity("phone", "electronics") == 0.5
        assert category_similarity("phone", "bottle") == 0.0

    def test_location_decays_with_distance(self):
        near = location_similarity("Main Library", "Admin Building")
        far = location_similarity("Main Library", "Hostels")
        assert location_similarity("Main Library", "Main Library") == 1.0
        assert near > far > 0

    def test_unknown_location_is_neutral(self):
        assert location_similarity("Other / Off-campus", "Main Library") == 0.3
