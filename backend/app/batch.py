"""Keeps the drinks in one menu refresh different from each other.

The batch is generated in parallel, so no drink's prompt can mention the others.
This compares the finished recipes in plain code and picks out the repeats, which
main.py then regenerates once with the rest of the batch in the prompt.
"""

from app.models import GeneratedDrink
from app.text import FREE_INGREDIENTS, core


def ingredient_set(drink: GeneratedDrink) -> set[tuple[str, ...]]:
    return {core(r.ingredient) for r in drink.ratios} - FREE_INGREDIENTS


def too_similar(a: GeneratedDrink, b: GeneratedDrink) -> bool:
    """Same name, or at least two shared ingredients making up more than half
    of the shorter recipe."""
    if a.name.strip().lower() == b.name.strip().lower():
        return True
    first, second = ingredient_set(a), ingredient_set(b)
    shared = len(first & second)
    return shared >= 2 and shared > min(len(first), len(second)) / 2


def find_repeats(drinks: list[GeneratedDrink]) -> list[int]:
    """Indexes of drinks too similar to an earlier one that is being kept."""
    kept: list[GeneratedDrink] = []
    repeats = []
    for i, drink in enumerate(drinks):
        if any(too_similar(drink, other) for other in kept):
            repeats.append(i)
        else:
            kept.append(drink)
    return repeats
