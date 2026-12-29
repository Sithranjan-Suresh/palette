import json

import pytest
from fastapi.testclient import TestClient

from app import validation
from app.batch import find_repeats
from app.costing import _parse_quantity, apply_computed_cost
from app.gap import GapTarget, wanted_temperature
from app.groq_client import PaletteModelError, PaletteRateLimitError
from app.main import app
from app.models import AvailableIngredient, GeneratedDrink
from app.validation import (
    GenerationFailedError,
    check_constraint_compliance,
    check_diet,
    check_flavor_target,
    generate_validated_drink,
)


def recipe(ingredients, steps=("Stir",), sweetness=5, body=5, temperature="iced", amount="1 oz"):
    return {
        "name": "Test Drink",
        "flavor": {
            "sweetness": sweetness, "acidity": 3, "body": body, "bitterness": 3,
            "temperature": temperature,
        },
        "ratios": [{"ingredient": i, "amount": amount} for i in ingredients],
        "steps": list(steps),
        "tasting_note": "Fine.",
        "estimated_cost": 2.0,
    }


def drink(*args, **kwargs):
    return GeneratedDrink.model_validate(recipe(*args, **kwargs))


@pytest.mark.parametrize(
    "ingredients, out, caught",
    [
        (["Whole Milk"], "whole milk", True),
        (["lemon"], "lemons", True),
        (["fresh strawberries"], "strawberry", True),
        (["milk"], "whole milk", True),
        (["pineapple juice"], "ice", False),
        (["oat milk"], "whole milk", False),
        # Banned words split across two neighbouring ingredients.
        (["oat", "milk"], "oat milk", True),  # "milk" alone is ambiguous
        (["brown sugar", "syrup of figs"], "sugar syrup", False),
    ],
)
def test_out_of_stock(ingredients, out, caught):
    assert bool(check_constraint_compliance(drink(ingredients), [out], [])) is caught


def test_out_of_stock_item_hidden_in_a_step():
    d = drink(["espresso"], steps=["Top with whole milk"])
    assert "step" in check_constraint_compliance(d, ["whole milk"], [])[0]


def test_must_use():
    assert check_constraint_compliance(drink(["espresso"]), [], ["honey"])
    assert not check_constraint_compliance(drink(["raw honey"]), [], ["honey"])


def test_unlisted_ingredient_is_flagged():
    d = drink(["espresso shot", "steamed whole milk", "ice cubes", "vanilla syrup"])
    issues = check_constraint_compliance(d, [], [], ["espresso", "whole milk"])
    assert len(issues) == 1 and "vanilla syrup" in issues[0]


def test_must_use_item_counts_as_available():
    assert not check_constraint_compliance(drink(["honey"]), [], ["honey"], ["espresso", "milk"])


def test_flavor_target():
    target = GapTarget(sweetness=5, body=5, min_distance=1, considered=1)
    assert not check_flavor_target(drink(["x"], sweetness=6.5), target, "iced only")
    assert check_flavor_target(drink(["x"], sweetness=9), target, None)
    assert check_flavor_target(drink(["x"], temperature="hot"), target, "iced only")
    assert not check_flavor_target(drink(["x"], sweetness=9), None, None)


def test_wanted_temperature_uses_whole_words():
    assert wanted_temperature("extra shot") is None
    assert wanted_temperature("Hot, no dairy") == "hot"
    assert wanted_temperature("iced only") == "iced"
    assert wanted_temperature("mix of hot and iced") is None


@pytest.mark.parametrize(
    "amount, expected",
    [("1/4 tsp", 0.25), ("1.5 oz", 1.5), ("1 1/2 oz", 1.5), ("120 ml", 4.06), ("1½ oz", 1.5), ("1/2 cup", 4), ("pinch", None)],
)
def test_parse_quantity(amount, expected):
    assert _parse_quantity(amount) == (expected and pytest.approx(expected, abs=0.01))


@pytest.mark.parametrize(
    "ingredient, style, caught",
    [
        ("whole milk", "no dairy, iced only", True),
        ("dairy milk", "dairy-free", True),
        ("half-and-half", "no dairy", True),
        ("oat milk", "no dairy", False),
        ("coconut cream", "vegan", False),
        ("non-dairy milk", "no dairy", False),
        ("honey", "vegan", True),
        ("honey", "no dairy", False),
        ("whole milk", "iced only", False),
    ],
)
def test_diet(ingredient, style, caught):
    assert bool(check_diet(drink([ingredient]), style)) is caught


def test_cost_uses_the_most_specific_price():
    prices = [
        AvailableIngredient(name="milk", cost_per_unit=1),
        AvailableIngredient(name="oat milk", cost_per_unit=2),
    ]
    d = drink(["steamed oat milk", "ice cubes"])
    apply_computed_cost(d, prices)
    assert (d.estimated_cost, d.cost_source, d.priced_with_reference_data) == (2, "computed", False)


def test_find_repeats():
    a = drink(["espresso", "oat milk", "cinnamon"])
    b = drink(["espresso", "steamed oat milk", "vanilla syrup"])
    c = drink(["matcha", "lemonade", "ice"])
    for i, d in enumerate((a, b, c)):
        d.name = f"Drink {i}"
    assert find_repeats([a, b, c]) == [1]


@pytest.fixture
def model(monkeypatch):
    """Queue fake model replies; returns the prompts the code sent."""
    def use(*replies):
        queue, prompts = list(replies), []

        def fake(_system, prompt):
            prompts.append(prompt)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, str) else json.dumps(reply)

        monkeypatch.setattr(validation, "chat_json", fake)
        return prompts
    return use


def test_clean_recipe_needs_one_call(model):
    prompts = model(recipe(["espresso"]))
    assert generate_validated_drink("s", "u", ["oat milk"]).constraint_warnings == []
    assert len(prompts) == 1


def test_retry_names_the_problem(model):
    prompts = model(recipe(["oat milk"]), recipe(["espresso"]))
    assert generate_validated_drink("s", "u", ["oat milk"]).constraint_warnings == []
    assert "'oat milk', which was marked out of stock" in prompts[1]


def test_keeps_the_better_attempt(model):
    model(recipe(["oat milk"]), recipe(["oat milk", "soy milk"]))
    result = generate_validated_drink("s", "u", ["oat milk", "soy milk"])
    assert len(result.constraint_warnings) == 1


@pytest.mark.parametrize("second", ["not json", PaletteRateLimitError("limit")])
def test_flagged_drink_survives_a_failed_retry(model, second):
    model(recipe(["oat milk"]), second)
    assert generate_validated_drink("s", "u", ["oat milk"]).constraint_warnings


@pytest.mark.parametrize("second", [recipe(["espresso"], amount="2"), PaletteModelError("gone")])
def test_two_unusable_replies_fail(model, second):
    model("not json", second)
    with pytest.raises(GenerationFailedError):
        generate_validated_drink("s", "u")


def test_model_cannot_write_its_own_warnings(model):
    model({**recipe(["espresso"]), "constraint_warnings": ["fake"]})
    assert generate_validated_drink("s", "u").constraint_warnings == []


@pytest.fixture
def client():
    return TestClient(app)


TWO_INGREDIENTS = {"available_ingredients": [{"name": "espresso"}, {"name": "milk"}]}


def test_errors_reach_the_browser_as_readable_json(client, model, monkeypatch):
    model(PaletteModelError("model gone"), PaletteModelError("model gone"))
    reply = client.post("/api/generate", json=TWO_INGREDIENTS)
    assert reply.status_code == 502 and "try again" in reply.json()["detail"]

    model(PaletteRateLimitError("limit"))
    assert client.post("/api/generate", json=TWO_INGREDIENTS).status_code == 429


def test_menu_refresh_replaces_a_repeat_and_keeps_partial_results(client, monkeypatch):
    calls = []

    def fake(_system, prompt):
        calls.append(prompt)
        if "already proposed" in prompt:
            return json.dumps({**recipe(["matcha", "honey"]), "name": "Replacement"})
        return json.dumps(recipe(["espresso", "milk"]))

    monkeypatch.setattr(validation, "chat_json", fake)
    monkeypatch.setattr(validation, "check_flavor_target", lambda *_: [])
    body = {"available_ingredients": [{"name": n} for n in ("espresso", "milk", "matcha", "honey")]}
    data = client.post("/api/menu-refresh", json={**body, "count": 2}).json()
    assert [i["drink"]["name"] for i in data["items"]] == ["Test Drink", "Replacement"]
    assert data["failed_count"] == 0 and len(calls) == 3


def test_oversized_requests_are_rejected(client):
    body = {"available_ingredients": [{"name": "x"}] * 51}
    assert client.post("/api/generate", json=body).status_code == 422


def test_generate_endpoint_checks_the_target(client, model):
    bad = recipe(["espresso"], sweetness=5, body=5)
    model(bad, bad)
    reply = client.post("/api/generate", json=TWO_INGREDIENTS)
    warnings = reply.json()["drink"]["constraint_warnings"]
    assert any("outside the target range" in w for w in warnings)
