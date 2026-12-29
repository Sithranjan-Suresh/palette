# Palette

**A flavor-space engine for cafés.** Enter what's actually in the building today — what's missing, what has to be used, what the drink needs to be — and Palette invents one complete, original drink in seconds: a name, a full build, a tasting note, a cost estimate, and a position on a live flavor map.

It doesn't look up a recipe. It computes one.

> It's 7am. The oat milk delivery didn't show up. Three drinks on the specials board can't be made, and the owner has about four minutes before the rush starts. This is the exact moment Palette is built for.

## How it works

Palette isn't a chatbot wrapper. The flavor-space gap a new drink should fill is **computed deterministically in Python** — a farthest-point grid search over the café's existing menu in (sweetness, body) space, finding the most under-served region — before the LLM is ever called. That computed target is then handed to the model as a hard constraint, not a suggestion, and rendered on the chart as a crosshair zone so the math is visible on screen, not hidden behind a response.

```
[ingredients + constraints]
        │
        ▼
[deterministic gap computation]  ──▶ shown live on the flavor chart as a target zone
        │
        ▼
[Groq · openai/gpt-oss-120b, JSON mode]
        │  asked to land inside the computed target window
        ▼
[checked in plain Python: schema, units, ingredients, target window]
        │  retry once with the exact problems; anything still wrong is shown as a warning
        │
        ▼
[chart point + printable recipe ticket, both update together]
```

## Stack

- **Frontend:** React + Vite, recharts for the flavor map and radar chart, framer-motion for animation, lucide-react for icons. Neo-brutalist visual direction — bold borders, hard offset shadows, bright flat colors — with a few light gamification touches (a "drinks invented" counter, a kept-menu count, achievement toasts) layered on top of the existing computation, not replacing it.
- **Backend:** FastAPI, Pydantic
- **LLM:** [Groq](https://groq.com) (`openai/gpt-oss-120b`, JSON mode) — chosen for latency, since regeneration on every tweak needs to feel instant
- No database — the baseline menu is a static seed file; session state lives in the browser

## Running locally

**Backend**
```
cd backend
python -m venv .venv
.venv/Scripts/activate   # or source .venv/bin/activate on macOS/Linux
pip install -r requirements.txt
cp .env.example .env     # add your GROQ_API_KEY
uvicorn app.main:app --reload --port 8000
```

**Frontend**
```
cd frontend
npm install
cp .env.example .env     # VITE_API_BASE_URL=http://localhost:8000
npm run dev
```

Open the printed local URL. Enter at least two ingredients, optionally flag what's out of stock, what must be used, and a style constraint, then compute a drink. Use the tweak pills to regenerate in place.

## What the checker does and doesn't catch

`backend/app/validation.py` checks every recipe after the model writes it, without a second model call:

- **Out of stock:** no ingredient or step uses a banned item. If the recipe just says "milk" when whole milk is out, it's flagged as unclear.
- **Must use and available:** at least one must-use item is present, and nothing comes from outside the entered list except water and ice.
- **Target:** sweetness, body and hot/iced match what was asked for (skipped for tweaks).
- **Diet:** "no dairy", "dairy-free" and "vegan" are checked against a short word list. This is a menu aid, not an allergy check.
- **Amounts:** every amount has a real unit.

It retries once. If the second try still breaks a rule, the better of the two is shown with warnings, so a flagged recipe can reach the screen.

It does not check other free-text rules, or whether the drink really tastes the way the model's numbers say.

Run the tests with `pip install -r requirements-dev.txt && pytest` from `backend/`. They use fake model replies, so no API key is needed. GitHub Actions runs them on every push.

## Menu refresh (batch mode)

Beyond inventing one drink, Palette can propose a coordinated set of 2-6 drinks that refresh the whole menu at once. This isn't N independent calls — `backend/app/gap.py`'s `compute_multi_gap_targets` runs greedy farthest-point sampling: each chosen gap target is folded into the point set before searching for the next one, so the targets jointly spread across the open flavor space instead of clustering on the single best gap. The drinks are then generated in parallel to keep the wait short. Because a parallel call can't see the others, `backend/app/batch.py` compares the finished recipes in code and regenerates any drink that repeats an earlier one, this time with the rest of the batch in the prompt. If the second try is still a repeat, the original stays.

## Project docs

- [`full_context.md`](full_context.md) — vision, problem, target user
- [`product_spec.md`](product_spec.md) — requirements, user stories, edge cases
- [`engineering_spec.md`](engineering_spec.md) — architecture, API, data model
- [`demo_script.md`](demo_script.md) — the 90-second demo
- [`TESTING.md`](TESTING.md) — manual test log from the hackathon
