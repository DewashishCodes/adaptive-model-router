from router.core.classifier import Bucket, Classification
from router.core.override import Override
from router.core.policy import decide

OPUS = "claude-opus-4-8"
SONNET = "claude-sonnet-5"
HAIKU = "claude-haiku-4-5-20251001"


def cls(bucket: Bucket, confidence: float = 0.9) -> Classification:
    return Classification(bucket=bucket, confidence=confidence)


class TestBucketMapping:
    def test_trivial_routes_cheap(self, routing):
        assert decide(cls(Bucket.TRIVIAL), OPUS, routing).model == HAIKU

    def test_complex_routes_top(self, routing):
        assert decide(cls(Bucket.COMPLEX), OPUS, routing).model == OPUS


class TestLowConfidenceEscalation:
    def test_low_confidence_escalates_one_tier(self, routing):
        # Uncertainty is resolved toward quality. A wrong cheap call costs more in wasted
        # iteration than it saves (PRD §9).
        confident = decide(cls(Bucket.TRIVIAL, 0.9), OPUS, routing)
        unsure = decide(cls(Bucket.TRIVIAL, 0.3), OPUS, routing)
        assert confident.model == HAIKU
        assert unsure.model == SONNET
        assert "low-confidence" in unsure.reason

    def test_escalation_cannot_run_off_the_top_of_the_table(self, routing):
        assert decide(cls(Bucket.COMPLEX, 0.1), OPUS, routing).model == OPUS


class TestCeiling:
    """The requested model is a ceiling, never a floor (DECISIONS.md D3)."""

    def test_never_routes_above_the_requested_model(self, routing):
        # Client asked for Sonnet. Even a genuinely complex task must not be silently
        # upgraded to Opus — that would RAISE the bill, which is the one thing a cost
        # router may never do.
        decision = decide(cls(Bucket.COMPLEX), SONNET, routing)
        assert decision.model == SONNET
        assert "capped-at-requested-model" in decision.reason

    def test_haiku_request_stays_on_haiku(self, routing):
        assert decide(cls(Bucket.COMPLEX), HAIKU, routing).model == HAIKU

    def test_ceiling_also_caps_an_explicit_override(self, routing):
        # Even the user forcing `!!` cannot push the bill above the model they configured.
        decision = decide(cls(Bucket.TRIVIAL), SONNET, routing, override=Override("top", "prefix"))
        assert decision.model == SONNET

    def test_downgrade_below_the_ceiling_is_always_allowed(self, routing):
        assert decide(cls(Bucket.TRIVIAL), SONNET, routing).model == HAIKU

    def test_unknown_unpriceable_model_does_not_crash(self, routing):
        # No basis to compare, so no cap. Fail open rather than guess.
        assert decide(cls(Bucket.TRIVIAL), "some-future-model", routing).model == HAIKU


class TestOverride:
    def test_override_beats_the_bucket(self, routing):
        decision = decide(cls(Bucket.COMPLEX), OPUS, routing, override=Override("cheap", "prefix"))
        assert decision.model == HAIKU
        assert decision.overridden is True
        assert "override:prefix" in decision.reason

    def test_unknown_tier_in_override_is_ignored_not_fatal(self, routing):
        decision = decide(cls(Bucket.TRIVIAL), OPUS, routing, override=Override("turbo", "header"))
        assert decision.model == HAIKU
        assert decision.overridden is False
        assert "override-ignored" in decision.reason


class TestHysteresis:
    def test_sticky_tier_prevents_dropping_mid_task(self, routing):
        # The task escalated to `top` last turn; this turn is a mechanical tool result.
        # Without stickiness we'd drop to Haiku mid-reasoning with the hard context live.
        decision = decide(cls(Bucket.TRIVIAL), OPUS, routing, sticky_tier="top")
        assert decision.model == OPUS
        assert "sticky:top" in decision.reason

    def test_sticky_tier_never_drags_a_request_down(self, routing):
        # Stickiness may only hold a tier UP. A cheap sticky tier must not suppress a
        # genuinely complex turn.
        decision = decide(cls(Bucket.COMPLEX), OPUS, routing, sticky_tier="cheap")
        assert decision.model == OPUS

    def test_override_beats_stickiness(self, routing):
        decision = decide(
            cls(Bucket.TRIVIAL), OPUS, routing,
            override=Override("cheap", "prefix"), sticky_tier="top",
        )
        assert decision.model == HAIKU
