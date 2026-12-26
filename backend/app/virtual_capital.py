"""Fixed INR virtual capital for new comparable Strategy Lab and paper runs."""

VIRTUAL_CAPITAL_INR = 20_000.0
LEGACY_PRACTICAL_CAPITAL_INR = 17_500.0  # archived Cycle 4 / historical plan context


def require_virtual_capital(capital: float) -> float:
    if capital != VIRTUAL_CAPITAL_INR:
        raise ValueError("New simulated runs require exactly INR 20,000 per strategy")
    return VIRTUAL_CAPITAL_INR
