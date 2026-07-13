from router.core.cost import Usage, compute, usage_from_response
from router.core.pricing import calculate_cost, lookup_pricing
from router.core.sse import UsageCapture

OPUS = "claude-opus-4-8"
HAIKU = "claude-haiku-4-5-20251001"


class TestPricing:
    def test_versioned_model_id_resolves_by_prefix(self):
        assert lookup_pricing("claude-haiku-4-5-20251001") == lookup_pricing("claude-haiku-4-5")

    def test_unknown_model_prices_at_zero_rather_than_raising(self):
        # An unpriced model must not crash a live request. It shows up as a zero-cost row,
        # which is a visible signal that the table needs an entry.
        assert calculate_cost("who-knows-1", 1000, 1000) == 0.0

    def test_cost_is_per_million_tokens(self):
        assert calculate_cost(OPUS, 1_000_000, 0) == 15.0
        assert calculate_cost(OPUS, 0, 1_000_000) == 75.0


class TestSavings:
    def test_downgrade_records_the_saving(self):
        report = compute(requested_model=OPUS, chosen_model=HAIKU, usage=Usage(10_000, 2_000))
        assert report.baseline > report.actual
        assert report.saved == round(report.baseline - report.actual, 8)

    def test_no_downgrade_means_no_saving(self):
        report = compute(OPUS, OPUS, Usage(10_000, 2_000))
        assert report.saved == 0.0

    def test_unpriced_baseline_does_not_invent_savings(self):
        # If we can't price what the client asked for, baseline is 0 and `saved` goes
        # negative. That is the honest answer — better a visibly wrong row than a
        # silently inflated savings number in the case study.
        report = compute("who-knows-1", HAIKU, Usage(10_000, 2_000))
        assert report.baseline == 0.0
        assert report.saved < 0


class TestUsageExtraction:
    def test_from_buffered_response(self):
        usage = usage_from_response({"usage": {"input_tokens": 10, "output_tokens": 5}})
        assert usage == Usage(10, 5)

    def test_missing_usage_block_is_zero_not_an_error(self):
        assert usage_from_response({}) == Usage(0, 0)


class TestSseUsageCapture:
    def test_captures_input_and_final_output_tokens(self):
        capture = UsageCapture()
        capture.feed(
            b'event: message_start\n'
            b'data: {"type":"message_start","message":{"usage":{"input_tokens":120,"output_tokens":1}}}\n\n'
            b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":40}}\n\n'
            b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":93}}\n\n'
        )
        # message_delta carries a running total, so the last one wins.
        assert capture.usage == Usage(120, 93)

    def test_survives_chunk_boundaries_mid_line(self):
        # The network splits wherever it likes; a JSON object cut in half must not be lost.
        raw = (
            b'data: {"type":"message_start","message":{"usage":{"input_tokens":7,"output_tokens":0}}}\n\n'
            b'data: {"type":"message_delta","usage":{"output_tokens":11}}\n\n'
        )
        capture = UsageCapture()
        for i in range(0, len(raw), 5):
            capture.feed(raw[i:i + 5])
        assert capture.usage == Usage(7, 11)

    def test_malformed_json_is_ignored_not_fatal(self):
        capture = UsageCapture()
        capture.feed(b'data: {not json\n\ndata: {"type":"message_delta","usage":{"output_tokens":3}}\n\n')
        assert capture.usage.output_tokens == 3

    def test_truncated_stream_yields_what_it_saw(self):
        capture = UsageCapture()
        capture.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":9,')
        assert capture.usage == Usage(0, 0)
