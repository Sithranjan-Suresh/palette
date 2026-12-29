"""Deterministic recipe costing.

The LLM always returns its own guess at `estimated_cost` as part of the JSON
contract (engineering_spec.md requires the field to always be present). But a
guess is exactly what Palette's whole pitch argues against. When a real price
is available for every ingredient in the recipe — either one the user typed
in, or a fallback from the bundled reference price table in
app/ingredient_prices.py — we throw the LLM's number away and compute the
true cost here instead: parse the leading quantity out of each ratio's
amount string (e.g. "1.5 pumps" -> 1.5) and multiply by that ingredient's
price. User-entered prices always take priority over the reference table.
Water and ice are free. The result is only labeled "computed" when every
ingredient in the recipe was priceable this way — a partially-priced recipe
keeps the LLM's estimate rather than silently mixing real and guessed
numbers into one misleading total.
"""

import re

from app.ingredient_prices import REFERENCE_PRICES
from app.models import AvailableIngredient, GeneratedDrink
from app.text import FREE_INGREDIENTS, core, same_ingredient

# Fraction alternative MUST come first: regex alternation takes the first
# branch that matches at all (not the longest overall match), so against
# "1/4 tsp" a decimal-first pattern would match just "1" and silently drop
# the "/4", undercounting the quantity.
_QUANTITY_RE = re.compile(r"^\s*([0-9]+\s*/\s*[0-9]+|[0-9]+(?:\.[0-9]+)?)")
_MIXED_NUMBER_RE = re.compile(r"^\s*([0-9]+)\s+([0-9]+\s*/\s*[0-9]+)")
_ML_RE = re.compile(r"^[\s0-9./]+(ml|milliliters?)\b", re.IGNORECASE)
_CUP_RE = re.compile(r"^[\s0-9./]+cups?\b", re.IGNORECASE)
ML_PER_OZ = 29.5735
OZ_PER_CUP = 8
_UNICODE_FRACTIONS = {"½": " 1/2", "¼": " 1/4", "¾": " 3/4", "⅓": " 1/3", "⅔": " 2/3"}


def _parse_quantity(amount: str) -> float | None:
    """Leading quantity of an amount. Millilitres become ounces, because liquid
    prices are per ounce: "120 ml" of milk is about 4 units, not 120. Cups likewise."""
    for symbol, fraction in _UNICODE_FRACTIONS.items():
        amount = amount.replace(symbol, fraction)
    mixed = _MIXED_NUMBER_RE.match(amount)
    if mixed:
        fraction = _parse_number(mixed.group(2))
        quantity = None if fraction is None else int(mixed.group(1)) + fraction
    else:
        quantity = _parse_number(amount)
    if quantity is not None and _ML_RE.match(amount):
        quantity /= ML_PER_OZ
    elif quantity is not None and _CUP_RE.match(amount):
        quantity *= OZ_PER_CUP
    return quantity


def _parse_number(amount: str) -> float | None:
    match = _QUANTITY_RE.match(amount)
    if not match:
        return None
    token = match.group(1).replace(" ", "")
    if "/" in token:
        num, den = token.split("/")
        try:
            return float(num) / float(den)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(token)
    except ValueError:
        return None


def _best_price(ingredient_name: str, prices: list[tuple[str, float]]) -> float | None:
    """Price of the matching name: an exact match first, then the most specific."""
    name = core(ingredient_name)
    best: tuple[int, float] | None = None
    for candidate, price in prices:
        other = core(candidate)
        if other == name:
            return price
        if other and same_ingredient(name, other) and (best is None or len(other) > best[0]):
            best = (len(other), price)
    return best[1] if best else None


def apply_computed_cost(drink: GeneratedDrink, available: list[AvailableIngredient]) -> None:
    """Mutates drink.estimated_cost / drink.cost_source / drink.priced_with_reference_data
    in place when every ratio ingredient is priceable (user price or reference fallback)."""
    total = 0.0
    user_prices = [(i.name, i.cost_per_unit) for i in available if i.cost_per_unit is not None]
    used_reference = False

    for ratio in drink.ratios:
        if core(ratio.ingredient) in FREE_INGREDIENTS:
            continue

        quantity = _parse_quantity(ratio.amount)
        if quantity is None:
            return  # can't fully price this recipe — leave the LLM's estimate as-is

        price = _best_price(ratio.ingredient, user_prices)
        if price is None:
            price = _best_price(ratio.ingredient, list(REFERENCE_PRICES.items()))
            if price is not None:
                used_reference = True

        if price is None:
            return  # no price from any source — leave the LLM's estimate as-is

        total += quantity * price

    # Sanity floor: a computed total below $0.50 almost always means the
    # recipe has implausibly tiny quantities or effectively no real ingredients
    # (e.g., 1 dash cinnamon + 1 oz water). In that case the LLM's own estimate
    # is more credible than our arithmetic — keep it and label honestly.
    if total < 0.50:
        return

    drink.estimated_cost = round(total, 2)
    drink.cost_source = "computed"
    drink.priced_with_reference_data = used_reference
