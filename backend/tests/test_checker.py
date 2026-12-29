import json

import groq
import httpx
import pytest
from fastapi.testclient import TestClient

from app import groq_client, validation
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
    check_temperature,
    check_tweak,
    generate_validated_drink,
    tidy,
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
    assert not check_flavor_target(drink(["x"], sweetness=6.5), target)
    assert check_flavor_target(drink(["x"], sweetness=9), target)
    assert not check_flavor_target(drink(["x"], sweetness=9), None)


def test_temperature():
    assert check_temperature(drink(["x"], temperature="hot"), "iced only")
    assert not check_temperature(drink(["x"], temperature="iced"), "iced only")


@pytest.mark.parametrize(
    "tweak, before, after, caught",
    [
        ("less sweet", 5, 4, False),
        ("less sweet", 5, 5, True),
        ("more sweet", 5, 3, True),
        ("less sweet", 0, 0, False),  # can't go lower
        ("remove dairy", 5, 5, False),
    ],
)
def test_tweak_moves_the_right_way(tweak, before, after, caught):
    old, new = drink(["x"], sweetness=before), drink(["x"], sweetness=after)
    assert bool(check_tweak(new, tweak, old)) is caught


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
    "amount, ingredient, expected",
    [
        ("1 tbsp", "honey", 0.5),
        ("3 tsp", "vanilla syrup", 0.5),
        ("1 tsp", "matcha powder", 1),  # priced per spoon
        ("4 leaves", "mint", None),
        ("2 sprigs", "mint", 2),
    ],
)
def test_quantity_depends_on_the_ingredient(amount, ingredient, expected):
    assert _parse_quantity(amount, ingredient) == expected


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


def groq_error(status, retry_after=None):
    request = httpx.Request("POST", "https://groq.test")
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    response = httpx.Response(status, headers=headers, request=request)
    kind = groq.RateLimitError if status == 429 else groq.APIStatusError
    return kind("error", response=response, body=None)


@pytest.fixture
def groq_replies(monkeypatch):
    """Queue replies from Groq itself; returns the models asked and the waits taken."""
    def use(*replies):
        queue, models, waits = list(replies), [], []

        def fake(model, _system, _user):
            models.append(model)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        monkeypatch.setattr(groq_client, "_complete", fake)
        monkeypatch.setattr(groq_client.time, "sleep", waits.append)
        return models, waits
    return use


@pytest.mark.parametrize("status", [429, 404, 500])
def test_fallback_model_answers_when_the_main_one_fails(groq_replies, status):
    models, waits = groq_replies(groq_error(status, 30), "{}")
    assert groq_client.chat_json("s", "u") == "{}"
    assert models == [groq_client.MODEL_NAME, groq_client.FALLBACK_MODEL] and waits == []


def test_short_limit_waits_once(groq_replies):
    models, waits = groq_replies(groq_error(429, 8), groq_error(429, 3), "{}")
    assert groq_client.chat_json("s", "u") == "{}"
    assert waits == [3] and len(models) == 3


def test_long_limit_fails_fast(groq_replies):
    _, waits = groq_replies(groq_error(429, 40), groq_error(429, 50))
    with pytest.raises(PaletteRateLimitError) as caught:
        groq_client.chat_json("s", "u")
    assert caught.value.retry_after == 40 and waits == []


def test_both_models_down(groq_replies):
    groq_replies(groq_error(500), groq_error(404))
    with pytest.raises(PaletteModelError):
        groq_client.chat_json("s", "u")


def test_rate_limit_message_says_how_long(client, model):
    model(PaletteRateLimitError("limit", 40))
    assert "about 40 seconds" in client.post("/api/generate", json=TWO_INGREDIENTS).json()["detail"]
    model(PaletteRateLimitError("limit", 5000))
    assert "come back later" in client.post("/api/generate", json=TWO_INGREDIENTS).json()["detail"]


def test_a_big_kept_menu_keeps_the_prompt_small(client, model):
    kept = {"name": "N" * 500, "flavor": recipe(["x"])["flavor"], "ingredients": ["i" * 200] * 20}
    prompts = model(recipe(["espresso"], sweetness=9, body=9), recipe(["espresso"]))
    client.post("/api/generate", json={**TWO_INGREDIENTS, "extra_menu": [kept] * 100})
    assert len(prompts[0]) < 8000


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Smooth \u2014 with a cinnamon finish.", "Smooth, with a cinnamon finish."),
        ("Bright\u2014tart", "Bright, tart"),
        ("2\u20133 oz", "2-3 oz"),
        ("Sweet -- then smoky", "Sweet, then smoky"),
        ("Finish strong \u2014", "Finish strong"),
        ("sweet\u2011balanced half-and-half", "sweet-balanced half-and-half"),
    ],
)
def test_tidy(text, expected):
    assert tidy(text) == expected


def test_generated_text_has_no_long_dashes(model):
    reply = recipe(["espresso"], steps=["Pour \u2014 then stir"])
    model({**reply, "name": "Velvet \u2014 Ember", "tasting_note": "Warm \u2013 smooth."})
    made = generate_validated_drink("s", "u").model_dump_json()
    assert "\u2014" not in made and "\u2013" not in made
