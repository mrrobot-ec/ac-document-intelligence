/**
 * Human-readable message extraction for API errors.
 *
 * The backend speaks two error shapes (see backend/app/core/errors.py and
 * the FastAPI default validation handler):
 *   • AppError problem  → { code, message, context? }            (404/422/502)
 *   • FastAPI validation → { detail: [{ loc, msg, type }, ...] }  (422)
 *
 * openapi-fetch hands the parsed JSON body of a non-2xx response back as the
 * `error` value (typed loosely as the 422 union / unknown), so callers can't
 * rely on a single field. This narrows whatever came back to a single sentence
 * suitable for inline display, falling back to a generic line.
 */

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** Pull the first non-empty string from a list of candidate keys. */
function firstString(obj: Record<string, unknown>, keys: readonly string[]): string | null {
  for (const k of keys) {
    const v = obj[k];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

/** Join FastAPI validation `detail` entries into one readable line. */
function fromValidationDetail(detail: unknown): string | null {
  if (!Array.isArray(detail)) return null;
  const msgs: string[] = [];
  for (const entry of detail) {
    if (isRecord(entry) && typeof entry.msg === "string" && entry.msg.trim()) {
      msgs.push(entry.msg.trim());
    }
  }
  return msgs.length > 0 ? msgs.join("; ") : null;
}

/**
 * Best-effort human message for an API/network error.
 * @param error the thrown value from a query/mutation (problem body, Error, or unknown)
 * @param fallback sentence used when nothing usable can be extracted
 */
export function problemMessage(error: unknown, fallback = "Something went wrong. Please try again."): string {
  if (error == null) return fallback;
  if (typeof error === "string") return error.trim() || fallback;

  if (isRecord(error)) {
    // AppError problem: { code, message }
    const msg = firstString(error, ["message", "detail", "title"]);
    if (msg) return msg;
    // FastAPI validation: { detail: [{ msg }, ...] }
    const fromDetail = fromValidationDetail(error.detail);
    if (fromDetail) return fromDetail;
  }

  if (error instanceof Error && error.message.trim()) return error.message.trim();
  return fallback;
}
