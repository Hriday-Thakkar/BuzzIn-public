const BASE = '/api';

/**
 * A readable message from an error response body (docs/plans/image-support.md
 * section 12). The backend sends three shapes: {error, message} from its own
 * errors, {error: "VALIDATION_ERROR", detail: [...]} for a 422, and
 * {detail: "..."} from HTTPException (e.g. game import). Reading only `detail`
 * showed a 422 as "[object Object]".
 */
function errorMessage(body: unknown, status: number): string {
  const err = (body ?? {}) as { message?: unknown; detail?: unknown };
  if (typeof err.message === 'string' && err.message) return err.message;
  if (Array.isArray(err.detail)) {
    const msgs = err.detail
      .map((d) => (d && typeof d === 'object' ? (d as { msg?: unknown }).msg : undefined))
      .filter((m): m is string => typeof m === 'string')
      .map((m) => m.replace(/^Value error, /, ''));
    if (msgs.length) return msgs.join('; ');
  }
  if (typeof err.detail === 'string' && err.detail) return err.detail;
  return `HTTP ${status}`;
}

async function apiFetch<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const token = localStorage.getItem('token');
  const res = await fetch(`${BASE}${path}`, {
    ...opts,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(opts.headers as Record<string, string> ?? {}),
    },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(errorMessage(err, res.status));
  }
  const text = await res.text();
  return text ? (JSON.parse(text) as T) : ({} as T);
}

/** Multipart request: no Content-Type header, so the browser sets the boundary itself. */
function sendForm<T>(method: 'POST' | 'PUT', path: string, form: FormData, signal?: AbortSignal): Promise<T> {
  const token = localStorage.getItem('token');
  return fetch(`${BASE}${path}`, {
    method,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
    signal,
  }).then(async (res) => {
    if (!res.ok) {
      const err: unknown = await res.json().catch(() => null);
      // The backend's 413/415 carry a message; nginx's own 413 (over its body
      // limit) is an HTML page, so give that one a readable message here.
      if (err === null && res.status === 413) throw new Error('File too large to upload.');
      throw new Error(errorMessage(err, res.status));
    }
    const text = await res.text();
    return (text ? JSON.parse(text) : {}) as T;
  });
}

/** Trigger a file download from a fetch response */
async function downloadFetch(path: string): Promise<void> {
  const token = localStorage.getItem('token');
  const res = await fetch(`${BASE}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(errorMessage(err, res.status));
  }
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = disposition.match(/filename="([^"]+)"/);
  const filename = match ? match[1] : 'download';
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export const api = {
  get: <T>(path: string) => apiFetch<T>(path),
  post: <T>(path: string, body?: unknown, signal?: AbortSignal) =>
    apiFetch<T>(path, {
      method: 'POST',
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    }),
  put: <T>(path: string, body?: unknown) =>
    apiFetch<T>(path, { method: 'PUT', body: body !== undefined ? JSON.stringify(body) : undefined }),
  patch: <T>(path: string, body?: unknown) =>
    apiFetch<T>(path, { method: 'PATCH', body: body !== undefined ? JSON.stringify(body) : undefined }),
  delete: <T>(path: string) => apiFetch<T>(path, { method: 'DELETE' }),
  /** POST multipart/form-data (for file uploads) */
  postForm: <T>(path: string, form: FormData, signal?: AbortSignal) => sendForm<T>('POST', path, form, signal),
  /** PUT multipart/form-data (replacing an uploaded file, e.g. a course image) */
  putForm: <T>(path: string, form: FormData) => sendForm<T>('PUT', path, form),
  download: downloadFetch,
};

/** Where an uploaded image is served (T8). No auth header needed: the ID is the capability. */
export function imageUrl(id: string): string {
  return `${BASE}/images/${id}`;
}
