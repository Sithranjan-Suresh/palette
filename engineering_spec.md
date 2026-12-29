# Engineering spec

## Overview

```
React app (Vercel)
   |  ingredients, constraints, tweak
   v
FastAPI (Render)
   1. gap.py         find the target on the flavor map
   2. prompting.py   build the prompt
   3. groq_client.py call the model, switch models if limited
   4. validation.py  check the recipe, retry once
   5. costing.py     add up the cost
   v
map and recipe card
```

There's no database. The starting menu is in `baseline_menu.py`, and drinks the user keeps are in the browser's `localStorage`.

## Data model

A drink's flavor has sweetness, acidity, body and bitterness from 0 to 10, plus hot or iced. Pydantic models are in `backend/app/models.py`:

- `MenuItem`: name, flavor, ingredients
- `GeneratedDrink`: name, flavor, amounts, steps, tasting note, cost, where the cost came from, and any warnings
- `GenerationRequest`: ingredients with optional prices, out of stock, must use, style, and for tweaks the tweak and the previous drink

The model never sets `cost_source` or `constraint_warnings`. The server overwrites both.

## API

| Route | Body | Returns |
|---|---|---|
| `GET /api/baseline-menu` | none | the six starting drinks |
| `POST /api/gap-target` | `style_constraint`, `extra_menu` | the target point and its range, with no model call |
| `POST /api/generate` | `GenerationRequest` | `drink`, `gap_target` |
| `POST /api/menu-refresh` | the same fields without the tweak, plus `count` (2 to 6) | `items`, `failed_count` |

`extra_menu` holds the drinks the user kept, up to 100. Errors come back as JSON with a `detail` message the page can show: 429 for rate limits, 502 when no usable recipe came back, 503 when the API key is missing.

## Design decisions

**The gap search stays between 1 and 9.** Without that, the farthest point is always a corner of the map, which no café would want.

**A refresh picks its targets one after another.** Each chosen target is added to the map before the next search, so they spread out. The drinks are then written in parallel. Parallel calls can't see each other, so `batch.py` compares the finished recipes and `main.py` replaces repeats one at a time.

**Rules are checked in code.** Asking a model whether it followed the rules would mean trusting the same kind of answer again. Matching is on whole words, so "ice" doesn't match "juice" and "lemons" matches "lemon".

**A flawed recipe beats an error page.** After one retry, the better attempt is shown with its warnings.

**The Groq SDK's own retries are off.** They sleep for as long as Groq asks, up to a minute each time, and the page looked frozen. `groq_client.py` switches to a second model instead and waits 10 seconds at most.

**Prompts are short.** The free tier allows 8,000 tokens a minute, so the prompt lists at most 20 menu drinks, one line each.

**Costs are all or nothing.** If one ingredient has no price, the whole total is labeled as the model's estimate. Millilitres, cups and spoonfuls of liquids are converted to ounces first.

## Deployment

Vercel builds `frontend/` and Render runs `backend/` from `render.yaml`. Both deploy from `main`. Render needs `GROQ_API_KEY`. `GROQ_MODEL` and `GROQ_FALLBACK_MODEL` are optional. Vercel needs `VITE_API_BASE_URL`.
