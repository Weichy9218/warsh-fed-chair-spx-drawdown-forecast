"""Regression checks for Woshi factor context packaging."""

from scripts import build_woshi_factor_contexts as builder


def test_agent_card_input_is_compact_and_keeps_seed():
    context = {
        "schema_version": "woshi_factor_context_v2",
        "case_id": "woshi_fed_chair",
        "generated_at": "2026-05-15T00:00:00Z",
        "as_of": "2026-05-15 Asia/Shanghai",
        "module": "F1_rates_liquidity",
        "factor": "F1_rates_liquidity",
        "title": "F1 Rates & Liquidity",
        "weight": 18,
        "focus": "rates",
        "output_contract": {"required_keys": builder.CONTRACT_KEYS},
        "resolution": {"price_source": "FRED SP500"},
        "double_counting_guardrail": "guardrail",
        "gap_policy": {"web_fillable_missing_data": []},
        "factor_card_seed": {
            "candidate": {"factor_score": 1, "confidence": "medium"},
            "raw_indicators": [{"id": "DGS10_level"}],
        },
        "historical_prior_summary": {
            "rolling_126_window_count": 100,
            "rolling_126_baseline": {"p50": -5},
            "fed_chair_transition_rows": [{"large": "omitted"}],
        },
        "previous_factor_card_summary": [],
        "missing_data": [],
        "source_files": {"market_state_features": "data/normalized/market/market_state_features.csv"},
    }

    payload = builder.build_agent_card_input(context)

    assert payload["schema_version"] == "woshi_agent_card_input_v1"
    assert payload["factor_card_seed"]["candidate"]["factor_score"] == 1
    assert "fed_chair_transition_rows" not in payload["historical_prior_summary"]
    assert payload["full_context_path"].endswith("F1_rates_liquidity.json")
