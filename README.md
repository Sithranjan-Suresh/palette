# Palette

Palette invents new café drinks from the ingredients you have in stock. You tell it what's on hand, what has run out and what needs to be used up, and it returns a drink with a name, amounts, steps, a tasting note and a cost.

Winner at BeanHacks, June 2026. Live at **[palette-two-coral.vercel.app](https://palette-two-coral.vercel.app)**. The server is on a free plan and sleeps when nobody is using it, so the first request can take about a minute.

## How it works

1. **Find a gap.** Every drink on the menu is a point on a sweetness and body map. Python searches a grid of 289 spots for the one farthest from every drink you already sell.
2. **Write the drink.** The model (`openai/gpt-oss-120b` on Groq) is told to land near that spot using only your ingredients.
3. **Check the recipe.** Python checks the result against your lists and the target. If it fails, the model gets one retry with the exact problems listed.
4. **Show what's left.** If the second try still breaks a rule, you see the better of the two with a warning on the card.

From there you can tweak the drink ("less sweet", "more body"), print the recipe, or add it to your menu. Drinks you add are saved in the browser, and the next search avoids them.

**Refresh whole menu** makes two to six drinks at once. Each gets its own gap. The model calls run in parallel, up to four at a time, and any drink too similar to another one is replaced.

## What gets checked

`backend/app/validation.py` covers:

- **Stock:** no ingredient or step uses something that's out. If the recipe just says "milk" when whole milk is out, it's flagged as unclear.
- **Must use:** at least one must-use item is in the recipe.
- **Available:** nothing comes from outside your list except water and ice.
- **Target:** sweetness and body land in the target range. For the tweak buttons, the right number has to move the right way.
- **Hot or iced:** matches what you asked for.
- **Diet:** "no dairy", "dairy-free" and "vegan" are checked against a short word list. This is a planning aid, so don't rely on it for allergies.
- **Amounts:** every amount has a real unit.

It doesn't check other free-text requests, such as "under $1". It also can't tell whether the drink tastes the way the model's numbers say.

## Cost

If every ingredient has a price, the cost is quantity times price, added up in `backend/app/costing.py`. Your prices come first, then a small table of rough reference prices. If anything can't be priced, the card shows the model's own guess and labels it as an estimate.

## Rate limits

Groq's limits are per model. When the main model is over its limit or down, the same prompt goes to `openai/gpt-oss-20b`. If both are limited, the server waits up to 10 seconds. If the wait is longer, it tells you when to try again.

## Stack

- **Frontend:** React, Vite, Recharts, Framer Motion, on Vercel
- **Backend:** FastAPI and Pydantic, on Render
- **Model:** Groq in JSON mode

There's no database. The starting menu is a fixed list of six drinks.

## Run it locally

Backend:

```
cd backend
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # add your GROQ_API_KEY
uvicorn app.main:app --reload --port 8000
```

Frontend, in a second terminal:

```
cd frontend
npm install
cp .env.example .env
npm run dev
```

Open the URL it prints.

## Tests

```
cd backend
pip install -r requirements-dev.txt
pytest
```

The tests use fake model replies, so you don't need an API key. GitHub Actions runs them on every push, along with the frontend lint and build.

## More docs

- [`engineering_spec.md`](engineering_spec.md): API, data model and design decisions
- [`product_spec.md`](product_spec.md): requirements and edge cases
- [`full_context.md`](full_context.md): the problem and who it's for
- [`demo_script.md`](demo_script.md): the hackathon demo
- [`TESTING.md`](TESTING.md): what has been tested, and how
