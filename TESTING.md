# Testing

## Automated

`backend/tests/test_checker.py` runs without an API key, using scripted model replies. It covers:

- the stock, must-use, diet, temperature, target and tweak checks
- the retry, and which recipe is kept when both tries have problems
- cost math, including fractions, millilitres, cups and spoonfuls
- replacing repeats in a menu refresh
- switching to the backup model, short waits, and the rate limit message
- request size limits

GitHub Actions runs these on every push, plus the frontend lint and build.

## By hand

Click through these before a demo:

1. Load a preset, compute a drink, and check that the point lands in the box.
2. Click each tweak and check that the point moves the right way.
3. Add the drink to the menu, reload, and check that it's still there.
4. Refresh the menu with four drinks and check that they differ.
5. List the same item as out of stock and must use, and check that the form objects.
6. Repeat step 1 on a phone-sized screen.

Each real drink uses one or two Groq requests, and the free tier has a daily cap.

## Bugs found during the hackathon

- The gap box disappeared as soon as a drink was made, so nobody could see the point land in it.
- The cost math read "1/4 tsp" as 1, because the pattern tried whole numbers before fractions.
- The first gap search always chose a corner of the map.
- Batches with few ingredients produced near copies of the same drink.
