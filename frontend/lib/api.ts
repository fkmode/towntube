export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export const UNAUTHORIZED_EVENT = "tt:unauthorized";

interface RequestOptions {
  method?: string;
  body?: unknown;
  formData?: FormData;
  signal?: AbortSignal;
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const init: RequestInit = {
    method: opts.method || "GET",
    credentials: "same-origin",
    cache: "no-store",
    signal: opts.signal,
  };
  if (opts.formData) {
    init.body = opts.formData;
  } else if (opts.body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.body);
  }

  let res: Response;
  try {
    res = await fetch(path, init);
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError("Impossible de joindre le serveur. Vérifiez que le backend est démarré.", 0, "network_error");
  }

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    const obj = (data || {}) as Record<string, unknown>;
    const raw = obj.message ?? obj.detail ?? `Erreur HTTP ${res.status}`;
    const message = typeof raw === "string" ? raw : JSON.stringify(raw);
    const code = typeof obj.code === "string" ? obj.code : "http_error";
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
    }
    throw new ApiError(message, res.status, code);
  }

  return data as T;
}

export const api = {
  get<T>(path: string, signal?: AbortSignal): Promise<T> {
    return apiRequest<T>(path, { signal });
  },
  post<T>(path: string, body?: unknown): Promise<T> {
    return apiRequest<T>(path, { method: "POST", body: body ?? {} });
  },
  patch<T>(path: string, body: unknown): Promise<T> {
    return apiRequest<T>(path, { method: "PATCH", body });
  },
  delete<T>(path: string): Promise<T> {
    return apiRequest<T>(path, { method: "DELETE" });
  },
  upload<T>(path: string, formData: FormData): Promise<T> {
    return apiRequest<T>(path, { method: "POST", formData });
  },
};

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Une erreur inattendue est survenue.";
}
