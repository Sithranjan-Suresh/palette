const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

const FRIENDLY_NETWORK_ERROR =
  "Can't reach the server. It sleeps when nobody is using it, so wait a minute and try again.";

function handleNetworkError(err) {
  // fetch() rejects with a TypeError in every browser, but the wording differs.
  if (err instanceof TypeError) throw new Error(FRIENDLY_NETWORK_ERROR);
  throw err;
}

/** Parsed body, or the server's own message as an Error. Copes with non-JSON error pages. */
async function readJson(res, fallback) {
  const data = await res.json().catch(() => null);
  if (!res.ok || data === null) {
    throw new Error(typeof data?.detail === "string" ? data.detail : fallback);
  }
  return data;
}

export async function fetchBaselineMenu() {
  const res = await fetch(`${API_BASE_URL}/api/baseline-menu`).catch(handleNetworkError);
  return readJson(res, "Couldn't load the café's menu.");
}

export async function fetchGapTarget(styleConstraint, extraMenu = []) {
  const res = await fetch(`${API_BASE_URL}/api/gap-target`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ style_constraint: styleConstraint || null, extra_menu: extraMenu }),
  }).catch(handleNetworkError);
  return readJson(res, "Couldn't compute the target zone.");
}

export async function generateDrink(generationRequest) {
  const res = await fetch(`${API_BASE_URL}/api/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(generationRequest),
  }).catch(handleNetworkError);
  return (await readJson(res, "Couldn't make a drink. Please try again.")).drink;
}

export async function refreshMenu(menuRefreshRequest) {
  const res = await fetch(`${API_BASE_URL}/api/menu-refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(menuRefreshRequest),
  }).catch(handleNetworkError);
  return readJson(res, "Couldn't refresh the menu. Please try again.");
}
