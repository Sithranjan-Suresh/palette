"""Rough reference prices, used only for ingredients the user hasn't priced.

These are ballpark figures with no source on file, so the UI labels any total that
uses them. Prices are in dollars per unit used in a recipe line: per shot for
espresso, per ounce for liquids, per spoon or piece for the rest. See
app/costing.py for the matching.
"""

REFERENCE_PRICES: dict[str, float] = {
    "espresso": 0.55,
    "coffee": 0.35,
    "cold brew concentrate": 0.40,
    "cold brew": 0.35,
    "whole milk": 0.06,
    "oat milk": 0.12,
    "almond milk": 0.11,
    "soy milk": 0.10,
    "heavy cream": 0.18,
    "honey": 0.20,
    "brown sugar syrup": 0.18,
    "vanilla syrup": 0.20,
    "caramel syrup": 0.20,
    "lavender syrup": 0.22,
    "maple syrup": 0.25,
    "simple syrup": 0.10,
    "cane sugar": 0.04,
    "cinnamon": 0.05,
    "nutmeg": 0.06,
    "matcha": 0.45,
    "black tea": 0.10,
    "green tea": 0.10,
    "lemon": 0.25,
    "lemonade": 0.12,
    "lime": 0.20,
    "mint": 0.15,
    "ginger syrup": 0.20,
    "pineapple juice": 0.15,
    "pumpkin puree": 0.20,
    "water": 0.0,
    "ice": 0.0,
}
