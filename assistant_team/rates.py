"""Conservative accounting primitives for the next research controller.

These functions do not launch anything. Prices and the credit conversion are
assumptions, not a provider bill. The caller must enforce every returned limit.
"""
import math

# Adaption's published model inference rates in credits / million tokens.
# https://docs.adaptionlabs.ai/inference-stacks/models/
INFERENCE_RATES = {
    'gemma-4-31b-it': (0.09, 0.05, 0.34),
    'glm-5.2': (1.40, 0.26, 4.40),
    'qwen3.5-397b': (0.55, 0.23, 3.50),
    'gemma-4-26b-a4b-it': (0.077, 0.043, 0.26),
    'qwen4-35b-a3b': (0.06, 0.003, 0.36),
    'deepseek-v4.1-flash-1017': (0.30, 0.006, 1.20),
    'glm-5.3-flash': (0.15, 0.03, 0.50),
    'nemotron-SEA-LION-v4.8-120b-a12b': (0.08, 0.016, 0.45),
    'qwen-SEA-LION-v5-397b-a17b-plus': (0.55, 0.23, 3.50),
}


def _amount(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f'{name} must be a finite nonnegative number')
    return value


def inference_credits(model, usage, provider_cost=None):
    """Use a per-response cost if provided, else estimate from token totals.

    CLI aggregate receipts do not provide the provider's cost. Charge all
    input at the uncached rate: a cautious approximation, not a guaranteed
    upper bound on undocumented cache-write or future provider charges.
    """
    if provider_cost is not None:
        return {'credits': _amount(provider_cost, 'provider_cost'), 'method': 'provider_receipt'}
    if model not in INFERENCE_RATES:
        raise ValueError('No published rates configured for this model')
    inputs = usage.get('input_tokens')
    outputs = usage.get('output_tokens')
    cached = usage.get('cached_input_tokens', 0)
    if any(type(x) is not int or x < 0 for x in (inputs, outputs, cached)) or cached > inputs:
        raise ValueError('Missing or inconsistent token usage')
    input_rate, _, output_rate = INFERENCE_RATES[model]
    return {'credits': (inputs * input_rate + outputs * output_rate) / 1_000_000,
            'method': 'token_estimate_all_input_uncached'}


def summary(*, modal_usd, codex_usd, adaption_inference_credits,
            operation_reserves_credits, observed_balance_decrease_credits,
            credit_usd_assumption, modal_pending_usd=0, adaption_pending_credits=0,
            e2b_usd=0, e2b_pending_usd=0):
    """Calculate one shared proxy budget without double-counting balance changes.

    Operation reserves are for costs lacking receipts, including voucher-covered
    training where the operator chooses the reserve. Provider balance changes may
    also contain inference already counted by receipts; use their maximum. Add
    unconfirmed operation reserves separately: this may conservatively double
    count them, but avoids assuming that an observed decrease covers them.
    """
    values = locals().copy()
    for key, value in values.items():
        _amount(value, key)
    if credit_usd_assumption <= 0:
        raise ValueError('An explicit positive USD-per-credit assumption is required')
    effective_credits = (max(adaption_inference_credits, observed_balance_decrease_credits)
                         + operation_reserves_credits + adaption_pending_credits)
    total = modal_usd + modal_pending_usd + e2b_usd + e2b_pending_usd + codex_usd + effective_credits * credit_usd_assumption
    return {'modal_usd_including_reserves': modal_usd + modal_pending_usd,
            'e2b_usd_including_reserves': e2b_usd + e2b_pending_usd,
            'adaption_accounted_credits': effective_credits,
            'adaption_usd_proxy': effective_credits * credit_usd_assumption,
            'total_usd_proxy_including_reserves': total,
            'credit_usd_assumption': credit_usd_assumption}


def can_reserve(totals, *, total_usd_limit, modal_usd_limit, new_modal_usd, new_adaption_credits,
                new_e2b_usd=0, e2b_usd_limit=None):
    """Require both a shared limit and a separate infrastructure Modal cap."""
    for key, value in locals().copy().items():
        if key != 'totals' and value is not None:
            _amount(value, key)
    if totals['modal_usd_including_reserves'] + new_modal_usd > modal_usd_limit:
        return False, 'Modal infrastructure ceiling'
    if new_e2b_usd and e2b_usd_limit is None:
        return False, 'E2B infrastructure ceiling required'
    if e2b_usd_limit is not None and totals['e2b_usd_including_reserves'] + new_e2b_usd > e2b_usd_limit:
        return False, 'E2B infrastructure ceiling'
    added = new_modal_usd + new_e2b_usd + new_adaption_credits * totals['credit_usd_assumption']
    if totals['total_usd_proxy_including_reserves'] + added > total_usd_limit:
        return False, 'Shared budget'
    return True, None
