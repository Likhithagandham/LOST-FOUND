"""Unit tests for agent decision logic (scoring + verification)."""
from datetime import UTC, datetime, timedelta

from app.agents.matching import score_pair, time_similarity
from app.agents.verification import grade_answers, questions_from_details, split_secret_details
from app.features.text import build_idf, tokenize

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def item(title, desc, *, category, location="Main Library", when=T0, colors=()):
    return {"title": title, "description": desc, "category": category, "location": location,
            "location_detail": "", "ai_summary": "", "occurred_at": when.isoformat(),
            "colors": list(colors), "tokens": tokenize(f"{title} {desc}"),
            "image_hash": None, "image_hist": None}


class TestMatchingScore:
    def _score(self, lost, found):
        return score_pair(lost, found, build_idf([lost["tokens"], found["tokens"]]))

    def test_true_match_scores_high_with_reasons(self):
        lost = item("Black leather wallet", "Black leather wallet with a metro card", category="wallet",
                    colors=["black"])
        found = item("Wallet found", "black leather wallet near the entrance, has metro card", category="wallet",
                     location="Admin Building", when=T0 + timedelta(hours=3), colors=["black"])
        result = self._score(lost, found)
        assert result.score >= 0.7
        assert any("Same category" in r for r in result.reasons)
        assert "image" not in result.breakdown  # no photos -> signal dropped, not zeroed

    def test_unrelated_items_score_low(self):
        lost = item("Blue water bottle", "steel bottle with dent", category="bottle")
        found = item("Calculator", "Casio scientific calculator", category="electronics", location="Hostels")
        assert self._score(lost, found).score < 0.3

    def test_found_before_lost_is_penalised(self):
        lost = item("Black wallet", "leather wallet", category="wallet")
        found = item("Black wallet", "leather wallet", category="wallet", when=T0 - timedelta(days=2))
        result = self._score(lost, found)
        assert result.breakdown["time"] == 0.0
        assert result.score < 0.4

    def test_time_similarity_decays(self):
        assert time_similarity(T0, T0 + timedelta(hours=1)) > time_similarity(T0, T0 + timedelta(days=7))
        assert time_similarity(T0, T0 - timedelta(hours=3)) > 0  # small clock slack allowed


class TestVerification:
    DETAILS = "Cat sticker on the back; name 'Riya K' written inside; last digits of serial 4821"

    def test_split_details(self):
        assert len(split_secret_details(self.DETAILS)) == 3

    def test_questions_do_not_leak_answers(self):
        questions = questions_from_details(self.DETAILS, "laptop")
        assert len(questions) == 3
        for q in questions:
            for secret in ("cat", "riya", "4821"):
                assert secret not in q["question"].lower()

    def test_true_owner_passes_and_guesser_fails(self):
        questions = questions_from_details(self.DETAILS, "laptop")
        owner = ["There's a cat sticker on the back", "Riya K is written inside", "serial ends 4821"]
        guesser = ["no stickers", "my name", "1234"]
        assert grade_answers(questions, owner) >= 0.6
        assert grade_answers(questions, guesser) < 0.3

    def test_empty_details_fall_back_to_generic_question(self):
        assert questions_from_details("", "wallet")[0]["question"] == "Describe your wallet in detail."
