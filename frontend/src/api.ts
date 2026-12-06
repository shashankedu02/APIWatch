/** Thin wrapper over fetch for the local APIWatch backend (proxied from /api by Vite in development). */
export async function api<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  if (response.status === 204) {
    return null as T;
  }
  return (await response.json()) as T;
}

/** FastAPI errors look like {"detail": "..."}; show just the message when we can. */
async function readError(response: Response): Promise<string> {
  const text = await response.text();
  try {
    const body = JSON.parse(text) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return body.detail.map((d) => (d as { msg?: string }).msg ?? "Invalid input").join("; ");
  } catch {
    // not JSON: fall through to the raw text
  }
  return text || `Request failed (${response.status})`;
}

export const jsonRequest = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
