import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from pydantic import BaseModel

from app.baseline_menu import BASELINE_MENU
from app.batch import find_repeats, too_similar
from app.costing import apply_computed_cost
from app.gap import compute_gap_target, compute_multi_gap_targets
from app.models import GeneratedDrink, GenerationRequest, MenuItem, MenuRefreshRequest
from app.prompting import build_generate_prompt, build_menu_refresh_prompt
from app.groq_client import MODEL_NAME, PaletteConfigError, PaletteRateLimitError
from app.validation import GenerationFailedError, generate_validated_drink

app = FastAPI(title="Palette API")

# For a hackathon with no auth and no user-sensitive data, we can safely
# open CORS to all origins. Set ALLOW_ALL_CORS=true on Render to avoid
# having to manually update FRONTEND_ORIGIN every time Vercel changes
# your preview URL.
_allow_all = os.environ.get("ALLOW_ALL_CORS", "").lower() in ("true", "1", "yes")

if _allow_all:
    allow_origins = ["*"]
else:
    _default_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    _extra_origin = os.environ.get("FRONTEND_ORIGIN")
    allow_origins = _default_origins + ([_extra_origin] if _extra_origin else [])

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=not _allow_all,  # credentials not compatible with wildcard origin
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {"status": "ok", "service": "palette-api", "model": MODEL_NAME}


@app.exception_handler(PaletteRateLimitError)
def rate_limited(_request: Request, exc: PaletteRateLimitError):
    if exc.retry_after is None:
        when = "Wait a minute and try again. If it keeps happening, the daily limit is used up."
    elif exc.retry_after <= 90:
        when = f"Try again in about {max(1, round(exc.retry_after))} seconds."
    else:
        when = "Today's limit is used up, so please come back later."
    return JSONResponse(
        status_code=429,
        content={
            "error": "rate_limit",
            "detail": f"The AI service's free limit was reached. {when}",
        },
    )


@app.exception_handler(GenerationFailedError)
def generation_failed(_request: Request, _exc: GenerationFailedError):
    return JSONResponse(
        status_code=502,
        content={
            "error": "generation_failed",
            "detail": "Couldn't make a drink right now. Please try again.",
        },
    )


@app.exception_handler(PaletteConfigError)
def not_configured(_request: Request, _exc: PaletteConfigError):
    return JSONResponse(
        status_code=503,
        content={"error": "not_configured", "detail": "The server is missing its AI key."},
    )


@app.get("/api/baseline-menu")
@app.post("/api/baseline-menu")
def baseline_menu() -> list[MenuItem]:
    return BASELINE_MENU


class GapTargetRequest(BaseModel):
    style_constraint: str | None = None
    extra_menu: list[MenuItem] = []


@app.post("/api/gap-target")
def gap_target(req: GapTargetRequest):
    combined_menu = BASELINE_MENU + req.extra_menu
    target = compute_gap_target(combined_menu, req.style_constraint)
    return target.as_dict()


@app.post("/api/generate")
def generate(req: GenerationRequest):
    combined_menu = BASELINE_MENU + req.extra_menu
    target = compute_gap_target(combined_menu, req.style_constraint)
    system_prompt, user_prompt = build_generate_prompt(req, combined_menu, target)
    is_tweak = bool(req.tweak and req.previous_drink)
    drink = generate_validated_drink(
        system_prompt,
        user_prompt,
        req.out_of_stock,
        req.must_use,
        available=[i.name for i in req.available_ingredients],
        target=None if is_tweak else target,
        style_constraint=req.style_constraint,
        tweak=req.tweak,
        previous_drink=req.previous_drink,
    )
    apply_computed_cost(drink, req.available_ingredients)
    return {"drink": drink, "gap_target": target.as_dict()}


_executor = ThreadPoolExecutor(max_workers=4)


@app.post("/api/menu-refresh")
async def menu_refresh(req: MenuRefreshRequest):
    combined_menu = BASELINE_MENU + req.extra_menu
    targets = compute_multi_gap_targets(combined_menu, req.count, req.style_constraint)

    generation_req = GenerationRequest(
        available_ingredients=req.available_ingredients,
        out_of_stock=req.out_of_stock,
        must_use=req.must_use,
        style_constraint=req.style_constraint,
    )

    loop = asyncio.get_running_loop()

    def generate_one(target, batch_so_far: list[GeneratedDrink]):
        """The drink, or the error that stopped it, so one failure can't sink the batch."""
        system_prompt, user_prompt = build_menu_refresh_prompt(
            generation_req, combined_menu, target, batch_so_far
        )
        try:
            return generate_validated_drink(
                system_prompt,
                user_prompt,
                req.out_of_stock,
                req.must_use,
                available=[i.name for i in req.available_ingredients],
                target=target,
                style_constraint=req.style_constraint,
            )
        except (PaletteRateLimitError, GenerationFailedError) as exc:
            return exc

    results = await asyncio.gather(
        *[loop.run_in_executor(_executor, generate_one, t, []) for t in targets]
    )
    pairs = [(r, t) for r, t in zip(results, targets) if isinstance(r, GeneratedDrink)]
    if not pairs:
        limited = next((r for r in results if isinstance(r, PaletteRateLimitError)), None)
        raise limited or GenerationFailedError("Every drink in the batch failed.")

    # Drinks were made in parallel, so replace any repeats now, one at a time.
    for i in find_repeats([drink for drink, _ in pairs]):
        old, target = pairs[i]
        others = [drink for j, (drink, _) in enumerate(pairs) if j != i]
        new = await loop.run_in_executor(_executor, generate_one, target, others)
        if isinstance(new, PaletteRateLimitError):
            break
        if (
            isinstance(new, GeneratedDrink)
            and len(new.constraint_warnings) <= len(old.constraint_warnings)
            and not any(too_similar(new, other) for other in others)
        ):
            pairs[i] = (new, target)

    for drink, _ in pairs:
        apply_computed_cost(drink, req.available_ingredients)
    return {
        "items": [{"drink": drink, "gap_target": t.as_dict()} for drink, t in pairs],
        "failed_count": len(results) - len(pairs),
    }
