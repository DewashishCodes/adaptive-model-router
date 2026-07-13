from router.core.override import detect, from_body

from tests.conftest import user


def body(content) -> dict:
    return {"model": "claude-opus-4-8", "messages": [{"role": "user", "content": content}]}


class TestPrefixParsing:
    def test_double_bang_forces_top(self):
        found, cleaned = from_body(body("!! redesign the auth layer"))
        assert found.tier == "top"
        assert cleaned["messages"][0]["content"] == "redesign the auth layer"

    def test_single_bang_forces_mid(self):
        found, _ = from_body(body("! add a test"))
        assert found.tier == "mid"

    def test_tilde_forces_cheap(self):
        found, _ = from_body(body("~ what does this function do"))
        assert found.tier == "cheap"

    def test_double_bang_wins_over_single(self):
        # "!" is a prefix of "!!" — match order matters, and getting it wrong silently
        # downgrades every top-tier override to mid.
        found, _ = from_body(body("!!urgent"))
        assert found.tier == "top"

    def test_no_prefix_leaves_body_untouched(self):
        original = body("just a normal message")
        found, cleaned = from_body(original)
        assert found is None
        assert cleaned is original  # not copied — the common path stays free


class TestPrefixStripping:
    """The prefix is UI, not content. The model must never see it."""

    def test_prefix_is_stripped_from_string_content(self):
        _, cleaned = from_body(body("~ explain this"))
        assert "~" not in cleaned["messages"][0]["content"]

    def test_prefix_is_stripped_from_block_content(self):
        _, cleaned = from_body(body([{"type": "text", "text": "!! rewrite it"}]))
        assert cleaned["messages"][0]["content"][0]["text"] == "rewrite it"

    def test_stripping_does_not_mutate_the_original_body(self):
        original = body("!! rewrite it")
        _, cleaned = from_body(original)
        assert original["messages"][0]["content"] == "!! rewrite it"
        assert cleaned["messages"][0]["content"] == "rewrite it"


class TestSourcePrecedence:
    def test_header_beats_prefix(self):
        found, cleaned = detect({"x-router-tier": "cheap"}, body("!! hard task"))
        assert found.tier == "cheap"
        assert found.source == "header"
        # ...but the prefix is still stripped, because it must never reach the model.
        assert cleaned["messages"][0]["content"] == "hard task"

    def test_prefix_used_when_no_header(self):
        found, _ = detect({}, body("!! hard task"))
        assert found.tier == "top"
        assert found.source == "prefix"


class TestNonUserTurns:
    def test_assistant_prefilled_turn_is_not_scanned(self):
        payload = {"messages": [{"role": "assistant", "content": "!! not an override"}]}
        found, _ = from_body(payload)
        assert found is None

    def test_tool_result_turn_is_not_scanned(self):
        payload = {"messages": [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t", "content": "!! from a file"},
        ]}]}
        found, _ = from_body(payload)
        assert found is None

    def test_empty_messages_does_not_crash(self):
        assert from_body({"messages": []}) == (None, {"messages": []})
