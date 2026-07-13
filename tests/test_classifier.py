from router.core.classifier import Bucket, classify

from tests.conftest import tool_result, user

ASSISTANT = {"role": "assistant", "content": "working on it"}


def body(*messages, **extra) -> dict:
    return {"model": "claude-opus-4-8", "messages": list(messages), **extra}


class TestToolResultTurns:
    """The highest-value signal: mechanical turns that carry most of a session's volume."""

    def test_tool_result_only_is_trivial(self):
        result = classify(body(user("read config.py"), ASSISTANT, tool_result()))
        assert result.bucket is Bucket.TRIVIAL
        assert "tool-result-only" in result.signals

    def test_failed_tool_result_is_not_trivial(self):
        # A tool that errored is the start of a debugging problem, not the continuation
        # of a mechanical one. Sending it to the cheap tier is exactly the trust-losing
        # mistake the PRD warns about.
        result = classify(body(user("run the tests"), ASSISTANT, tool_result(is_error=True)))
        assert result.bucket is Bucket.MODERATE
        assert "tool-error" in result.signals


class TestConfirmations:
    def test_bare_confirmation_is_trivial(self):
        for text in ["yes", "go ahead", "continue", "lgtm", "ok"]:
            assert classify(body(user("x"), ASSISTANT, user(text))).bucket is Bucket.TRIVIAL

    def test_confirmation_word_inside_a_real_question_is_not_a_confirmation(self):
        result = classify(body(
            user("x"), ASSISTANT,
            user("yes, but why does the worker deadlock when the queue drains concurrently?"),
        ))
        assert result.bucket is Bucket.COMPLEX


class TestEscalation:
    def test_escalator_keywords_with_substance_go_complex(self):
        result = classify(body(user(
            "refactor the auth layer to use JWT rotation, and explain the trade-offs "
            "against the current session-cookie approach before you touch anything."
        )))
        assert result.bucket is Bucket.COMPLEX

    def test_terse_escalator_is_ambiguous_and_says_so(self):
        # "debug this" mid-conversation could be hard or trivial. The classifier must not
        # pretend to know — it reports low confidence and lets the policy escalate.
        result = classify(body(user("x"), ASSISTANT, user("debug this")))
        assert result.bucket is Bucket.MODERATE
        assert result.confidence < 0.5

    def test_thinking_enabled_forces_complex(self):
        result = classify(body(user("hi"), thinking={"type": "enabled", "budget_tokens": 4000}))
        assert result.bucket is Bucket.COMPLEX
        assert result.confidence == 1.0


class TestStructure:
    def test_short_midconversation_turn_is_simple(self):
        result = classify(body(user("x"), ASSISTANT, user("now add a docstring to it")))
        assert result.bucket is Bucket.SIMPLE

    def test_first_turn_carries_more_weight_than_the_same_text_later(self):
        text = "now add a docstring to it"
        first = classify(body(user(text)))
        later = classify(body(user("x"), ASSISTANT, user(text)))
        assert first.bucket is Bucket.MODERATE
        assert later.bucket is Bucket.SIMPLE

    def test_long_prompt_without_keywords_still_goes_complex(self):
        result = classify(body(user("x"), ASSISTANT, user("a " * 400)))
        assert result.bucket is Bucket.COMPLEX

    def test_empty_messages_does_not_crash(self):
        assert classify(body()).bucket is Bucket.MODERATE
