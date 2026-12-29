"""Generation validation and closed-loop self-correction.

This is deliberately a different kind of capability from app/gap.py and
app/costing.py: those compute a number before the LLM runs. This module
verifies the LLM's own output against hard constraints AFTER it runs, using
plain Python (substring checks against the recipe's actual ingredient list —
not another LLM call asking "did you follow the rules?", which would just be
trusting the model to grade itself), and closes the loop by retrying once
with the specific, code-detected problems listed out. If the recipe still
violates a constraint after the corrective retry, it is not discarded
(per product_spec.md: never return a broken/empty result) — it's returned
with the violations attached so the UI can show an honest warning instead of
silently serving a recipe that, say, uses an out-of-stock ingredient.

Of the free-text style box, only hot/iced and "no dairy"/"vegan" are checked.
Whether the drink would really taste the way the model's numbers say isn't.
"""

import json
import re

from pydantic import ValidationError

from app.gap import GapTarget, wanted_temperature
from app.groq_client import PaletteModelError, PaletteRateLimitError, chat_json
from app.models import GeneratedDrink
from app.prompting import build_correction_prompt
from app.text import FREE_INGREDIENTS, contains, core, same_ingredient, words

BAD_UNIT_PATTERN = re.compile(r"\b(units?|parts?|portions?)\b", re.IGNORECASE)
# "2" or "1 1/2" with nothing after it: no unit at all.
BARE_NUMBER_PATTERN = re.compile(r"^[\d\s./]+$")

DAIRY_WORDS = {"milk", "cream", "butter", "yogurt", "cheese", "ghee", "whey", "custard"}
PLANT_WORDS = {
    "oat", "almond", "soy", "coconut", "cashew", "rice", "hemp", "macadamia", "pea",
    "pistachio", "hazelnut", "peanut", "cocoa", "vegan", "plant", "nondairy",
}
NON_VEGAN_WORDS = {"honey", "egg", "gelatin"}


class GenerationFailedError(Exception):
    """Raised when the LLM fails to produce valid, well-formed JSON after one retry."""


class _SoftValidationError(ValueError):
    """Internal: JSON parsed and matched the schema, but failed a check
    (bad units / unit mismatch) that should trigger a corrective retry."""


def _check_units(drink: GeneratedDrink) -> list[str]:
    issues = []
    for ratio in drink.ratios:
        if BAD_UNIT_PATTERN.search(ratio.amount):
            issues.append(
                f"Ratio amount '{ratio.amount}' for '{ratio.ingredient}' uses a "
                "non-physical unit (e.g. 'units', 'parts') instead of a real bar/kitchen unit."
            )
        elif BARE_NUMBER_PATTERN.match(ratio.amount):
            issues.append(f"Ratio amount '{ratio.amount}' for '{ratio.ingredient}' has no unit.")
    return issues


def _is_available(ingredient: str, available: list[tuple[str, ...]]) -> bool:
    name = core(ingredient)
    return name in FREE_INGREDIENTS or any(same_ingredient(name, item) for item in available)


def check_diet(drink: GeneratedDrink, style_constraint: str | None) -> list[str]:
    """Checks "no dairy" / "dairy-free" / "vegan" against a short word list.
    A menu-planning aid, not an allergy check."""
    style = words(style_constraint or "")
    vegan = "vegan" in style
    no_dairy = vegan or any(
        contains(style, phrase)
        for phrase in [("no", "dairy"), ("dairy", "free"), ("non", "dairy"), ("without", "dairy")]
    )
    violations = []
    for ratio in drink.ratios:
        name = words(ratio.ingredient)
        dairy = set(name) & DAIRY_WORDS or contains(name, ("half", "and", "half"))
        plant = set(name) & PLANT_WORDS or any(
            contains(name, p) for p in [("non", "dairy"), ("dairy", "free")]
        )
        if no_dairy and dairy and not plant:
            violations.append(f"Recipe uses '{ratio.ingredient}', but no dairy was requested.")
        elif vegan and set(name) & NON_VEGAN_WORDS:
            violations.append(f"Recipe uses '{ratio.ingredient}', which isn't vegan.")
    return violations


def check_constraint_compliance(
    drink: GeneratedDrink,
    out_of_stock: list[str],
    must_use: list[str],
    available: list[str] | None = None,
) -> list[str]:
    """Deterministic (no LLM) check of the recipe's ingredients and steps.

    Matching is on whole words, so "ice" does not match "juice" and "lemons"
    does match "lemon". When the recipe is vaguer than the rule ("milk" when
    "whole milk" is out), code can't tell which one was meant, so it says so
    instead of passing the recipe.
    """
    ingredients = [(r.ingredient, words(r.ingredient)) for r in drink.ratios]
    steps = [words(step) for step in drink.steps]
    violations = []

    for item in out_of_stock:
        banned = words(item)
        if not banned:
            continue
        if any(contains(tokens, banned) for _, tokens in ingredients):
            violations.append(f"Recipe uses '{item}', which was marked out of stock.")
            continue
        vague = next(
            (name for name, tokens in ingredients if tokens and banned[-len(tokens):] == tokens), None
        )
        if vague:
            violations.append(
                f"Recipe says '{vague}' without saying which kind, and '{item}' is out of stock."
            )
        elif any(contains(step, banned) for step in steps):
            violations.append(f"A step mentions '{item}', which was marked out of stock.")

    required = [words(item) for item in must_use if words(item)]
    if required and not any(contains(tokens, r) for _, tokens in ingredients for r in required):
        violations.append(
            f"Recipe doesn't use any of the must-use ingredients ({', '.join(must_use)})."
        )

    # Must-use items are in the building even if they weren't listed twice.
    on_hand = [core(name) for name in [*(available or []), *must_use] if words(name)]
    if available and on_hand:
        for name, _ in ingredients:
            already_reported = any(contains(words(name), words(item)) for item in out_of_stock)
            if not already_reported and not _is_available(name, on_hand):
                violations.append(f"Recipe uses '{name}', which isn't on the available list.")

    return violations


def check_flavor_target(
    drink: GeneratedDrink, target: GapTarget | None, style_constraint: str | None
) -> list[str]:
    """Did the drink land where the gap search told it to? Checks the numbers
    the model reported; it can't check how the drink would actually taste."""
    if target is None:
        return []
    violations = []
    window = target.as_dict()
    for axis in ("sweetness", "body"):
        low, high = window[f"{axis}_range"]
        value = getattr(drink.flavor, axis)
        if not low <= value <= high:
            violations.append(
                f"{axis.capitalize()} is {value:g}, outside the target range {low:g} to {high:g}."
            )
    wanted = wanted_temperature(style_constraint)
    if wanted and drink.flavor.temperature != wanted:
        violations.append(f"Drink is {drink.flavor.temperature}, but {wanted} was requested.")
    return violations


def _parse(raw: str) -> GeneratedDrink:
    data = json.loads(raw)
    drink = GeneratedDrink.model_validate(data)
    unit_issues = _check_units(drink)
    if unit_issues:
        raise _SoftValidationError("; ".join(unit_issues))
    return drink


def generate_validated_drink(
    system_prompt: str,
    user_prompt: str,
    out_of_stock: list[str] | None = None,
    must_use: list[str] | None = None,
    available: list[str] | None = None,
    target: GapTarget | None = None,
    style_constraint: str | None = None,
) -> GeneratedDrink:
    """Call Groq, validate shape + units, then check every rule in code.

    Retries once with the detected problems listed. If neither attempt is
    clean, returns the usable attempt with fewer violations, with those
    violations in `constraint_warnings`. Raises only when neither attempt
    could be parsed. Pass `target=None` for tweaks, which are meant to move
    away from the original target.
    """

    def check(drink: GeneratedDrink) -> list[str]:
        return check_constraint_compliance(
            drink, out_of_stock or [], must_use or [], available
        ) + check_diet(drink, style_constraint) + check_flavor_target(drink, target, style_constraint)

    best: GeneratedDrink | None = None
    prompt = user_prompt
    last_error: Exception | None = None

    for _ in range(2):
        try:
            drink = _parse(chat_json(system_prompt, prompt))
        except PaletteRateLimitError:
            if best is None:
                raise
            return best  # a flagged drink beats an error page
        except (json.JSONDecodeError, ValidationError, _SoftValidationError, PaletteModelError) as exc:
            last_error = exc
            issues = [str(exc)]
        else:
            issues = check(drink)
            # Assigned even when empty: the model must not set its own warnings.
            drink.constraint_warnings = issues
            if not issues:
                return drink
            if best is None or len(issues) < len(best.constraint_warnings):
                best = drink
        prompt = build_correction_prompt(user_prompt, issues)

    if best is None:
        raise GenerationFailedError(
            "No usable recipe after two tries (bad JSON, bad units, or a model error)."
        ) from last_error
    return best
