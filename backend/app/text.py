"""Whole-word ingredient matching, shared by the checker and the costing code."""

import re

# Words that describe how an ingredient is prepared, not which ingredient it is.
DESCRIPTORS = {
    "fresh", "freshly", "ground", "steamed", "frothed", "chilled", "cold", "hot",
    "brewed", "squeezed", "powder", "powdered", "shot", "cube", "crushed", "filtered",
}
FREE_INGREDIENTS = {("water",), ("ice",)}


def words(text: str) -> tuple[str, ...]:
    """Lowercase whole words with simple plurals removed: "Lemons" -> ("lemon",)."""
    result = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        result.append(word)
    return tuple(result)


def contains(text: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    """True when `phrase` appears in `text` as consecutive whole words."""
    n = len(phrase)
    return n > 0 and any(text[i : i + n] == phrase for i in range(len(text) - n + 1))


def core(name: str) -> tuple[str, ...]:
    """The ingredient's words without preparation words: "ice cubes" -> ("ice",)."""
    all_words = words(name)
    return tuple(w for w in all_words if w not in DESCRIPTORS) or all_words


def same_ingredient(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    return contains(a, b) or contains(b, a)
