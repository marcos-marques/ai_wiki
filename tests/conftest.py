"""Pytest + Hypothesis shared configuration.

Registers a Hypothesis profile that runs a minimum of 100 examples per
property, per the design's Testing Strategy (>=100 iterations per property).
The profile is activated by default when the test suite loads.
"""

from __future__ import annotations

from hypothesis import HealthCheck, settings

# Minimum number of generated examples per property test.
MIN_EXAMPLES = 100

settings.register_profile(
    "ai-wiki",
    max_examples=MIN_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

settings.load_profile("ai-wiki")
