from router.core.session import SessionStore, fingerprint

from tests.conftest import user


class TestFingerprint:
    def test_stable_across_turns_of_the_same_conversation(self):
        # The whole mechanism depends on this: the key must not drift as the conversation
        # grows, or stickiness silently never applies.
        turn_1 = {"system": "you are helpful", "messages": [user("fix the parser")]}
        turn_5 = {"system": "you are helpful", "messages": [
            user("fix the parser"),
            {"role": "assistant", "content": "ok"},
            user("now add a test"),
        ]}
        assert fingerprint(turn_1) == fingerprint(turn_5)

    def test_differs_across_conversations(self):
        a = {"system": "s", "messages": [user("fix the parser")]}
        b = {"system": "s", "messages": [user("write a README")]}
        assert fingerprint(a) != fingerprint(b)

    def test_differs_when_the_system_prompt_changes(self):
        a = {"system": "you are helpful", "messages": [user("hi")]}
        b = {"system": "you are terse", "messages": [user("hi")]}
        assert fingerprint(a) != fingerprint(b)

    def test_handles_missing_system_and_block_content(self):
        assert fingerprint({"messages": [{"role": "user", "content": [{"type": "text", "text": "x"}]}]})


class TestStickyTier:
    def test_unknown_key_has_no_sticky_tier(self):
        assert SessionStore().get("nope") is None

    def test_observed_tier_becomes_sticky(self):
        store = SessionStore()
        store.observe("k", "top")
        assert store.get("k") == "top"

    def test_stickiness_decays_after_sticky_turns(self):
        store = SessionStore(sticky_turns=2)
        store.observe("k", "top")       # escalate — opens the window
        store.observe("k", "top")       # hold — burns a turn
        store.observe("k", "top")       # hold — burns the last turn
        assert store.get("k") is None

    def test_escalating_refreshes_the_window(self):
        # Easy to enter, slow to leave: a fresh escalation resets the countdown.
        store = SessionStore(sticky_turns=2)
        store.observe("k", "mid")
        store.observe("k", "mid")
        store.observe("k", "top")
        assert store.get("k") == "top"

    def test_expires_on_ttl(self):
        now = [0.0]
        store = SessionStore(ttl_seconds=100, clock=lambda: now[0])
        store.observe("k", "top")
        now[0] = 101
        assert store.get("k") is None

    def test_decay_drops_the_entry(self):
        store = SessionStore()
        store.observe("k", "top")
        store.decay("k")
        assert store.get("k") is None
