export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

export async function request<T>(
  path: string,
  init: { method?: string; body?: unknown; headers?: Record<string, string>; signal?: AbortSignal; as?: "text" } = {},
): Promise<T> {
  // Written out, not imported, so that the normal build drops the branch and the recording with it.
  if (import.meta.env.MODE === "recorded") {
    const { answer, recording } = await import("./recorded");
    return answer(await recording(), path, init.method ?? (init.body === undefined ? "GET" : "POST")) as T;
  }
  let response: Response;
  try {
    response = await fetch(path, {
      method: init.method ?? (init.body === undefined ? "GET" : "POST"),
      headers: {
        ...(init.body === undefined ? {} : { "Content-Type": "application/json" }),
        ...init.headers,
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: init.signal,
    });
  } catch (cause) {
    if (init.signal?.aborted) throw cause;
    throw new ApiError("unreachable", "The API could not be reached.", 0);
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as {
      error?: { code: string; message: string; details: Record<string, unknown> };
    } | null;
    const error = body?.error;
    throw new ApiError(
      error?.code ?? "http_error",
      error?.message ?? `The API answered ${response.status}.`,
      response.status,
      error?.details,
    );
  }
  return (init.as === "text" ? response.text() : response.json()) as Promise<T>;
}
