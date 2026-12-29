# Product spec

## Requirements

1. List ingredients with optional prices. No login.
2. Flag what's out of stock and what must be used, and add a free-text style.
3. Show the starting menu (six drinks) on a flavor map.
4. Return one drink with a name, flavor numbers, amounts, numbered steps, a tasting note and a cost.
5. Show the new drink on the map in its own color, next to the gap it was meant to fill.
6. Tweak the drink in place without reloading the page.
7. Print the recipe.
8. Make two to six drinks at once for a full menu refresh.
9. Save chosen drinks to the menu and count them in the next gap search.

## Edge cases

| Case | What happens |
|---|---|
| Fewer than two ingredients | The form asks for at least two. |
| Same item out of stock and must use | The form asks you to remove one. |
| A rule still broken after the retry | The recipe is shown with a warning. |
| Unreadable reply from the model | One retry, then a clear error message. |
| One drink in a batch fails | The others are shown, with a note about the missing one. |
| Rate limit reached | The backup model is used. If that's limited too, the message says when to try again. |
| Server asleep | The page keeps trying to load the menu and explains the wait if it can't. |
| Double clicks | Only one request runs at a time. |

## Not built

- Checks for free-text styles other than hot, iced, no dairy and vegan
- Sharing a recipe by link
- Accounts, or a menu that follows you to another device
