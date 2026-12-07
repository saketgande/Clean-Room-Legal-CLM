// Core HTTP + SSE client for the Legal CLM backend.
import type { ApiError, TokenResponse } from "./types";
import { ConnectionMonitor, PROBE_TIMEOUT_MS, SERVER_DOWN_MESSAGE, isNetworkFailure } from "./connection";
import { plainErrorMessage } from "./plain-error";

function defaultApiBase() {
  if (typeof window === "undefined") return "http://localhost:8000/api/v1";
  const host = window.location.hostname;
  if (host === "localhost" || host === "127.0.0.1" || host === "::1")
    return "http://localhost:8000/api/v1";
  return "/api/v1";
}

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || defaultApiBase();

const ACCESS_KEY = "aegis.access_token";

// Refresh tokens are NOT stored client-side any more — they live in an
// HttpOnly cookie set by the backend. The frontend never reads or writes the
// refresh token directly; we just send `credentials: 'include'` on /auth/refresh
// so the cookie is attached automatically. This removes the previous risk where
// any XSS could exfiltrate a 30-day persistent session from localStorage.
//
// Access tokens still live in localStorage because they're sent on every
// request as `Authorization: Bearer ...`. They're short-lived (default 60min)
// and revocable server-side via the access-token jti list, which limits blast
// radius if an XSS does land.
export const tokenStore = {
  get access() {
    if (typeof window === "undefined") return null;
    return window.localStorage.getItem(ACCESS_KEY);
  },
  set(tokens: { access_token: string }) {
    if (typeof window === "undefined") return;
    window.localStorage.setItem(ACCESS_KEY, tokens.access_token);
  },
  clear() {
    if (typeof window === "undefined") return;
    window.localStorage.removeItem(ACCESS_KEY);
  },
};

export class HttpError extends Error implements ApiError {
  status: number;
  detail?: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

/** Status 0 means the request never got any reply from the server (it is down, or there is no network). */
export const NO_REPLY_STATUS = 0;

/** "Are you there?": any reply at all, even a 401, proves the server is up. Used only when a request is slow. */
async function probeServer(): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
  try {
    await fetch(`${API_BASE}/auth/me`, { headers: authHeaders(), credentials: "include", signal: controller.signal });
    return true;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** Watches every API call so the app can say "can't reach the server" instead of spinning silently. */
export const connectionMonitor = new ConnectionMonitor({ probe: probeServer });

/** `fetch`, plus: tell the connection monitor what happened, and turn "nothing answered" into a readable error. */
async function trackedFetch(url: string, init: RequestInit): Promise<Response> {
  const finished = connectionMonitor.requestStarted();
  try {
    const res = await fetch(url, init);
    connectionMonitor.serverAnswered();
    return res;
  } catch (err) {
    if (isNetworkFailure(err)) {
      connectionMonitor.serverNotAnswering();
      throw new HttpError(NO_REPLY_STATUS, SERVER_DOWN_MESSAGE);
    }
    throw err;
  } finally {
    finished();
  }
}

function authHeaders(extra?: HeadersInit): HeadersInit {
  const headers: Record<string, string> = {};
  const token = tokenStore.access;
  if (token) headers.Authorization = `Bearer ${token}`;
  return { ...headers, ...(extra as Record<string, string>) };
}

async function parseError(res: Response): Promise<HttpError> {
  let detail: unknown;
  let message = `${res.status} ${res.statusText}`;
  try {
    const body = await res.json();
    detail = body;
    if (typeof body?.detail === "string") message = body.detail;
    else if (Array.isArray(body?.detail) && body.detail[0]?.msg)
      message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    else if (typeof body?.message === "string") message = body.message;
  } catch {
    /* non-JSON error body */
  }
  // `detail` keeps the server's own body for anyone debugging; only the text shown to the person is rewritten.
  return new HttpError(res.status, plainErrorMessage(res.status, message), detail);
}

let refreshing: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  // The refresh token is in an HttpOnly cookie set by /auth/login. We just
  // need to include credentials on this request — the backend reads the
  // cookie, mints a new access token, and rotates the cookie.
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const res = await fetch(`${API_BASE}/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({}),
        });
        if (!res.ok) return false;
        const data = (await res.json()) as TokenResponse;
        tokenStore.set(data);
        return true;
      } catch {
        return false;
      } finally {
        refreshing = null;
      }
    })();
  }
  return refreshing;
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  /** Send body as raw FormData (file uploads) instead of JSON. */
  form?: FormData;
  /** Skip auth refresh-retry (used by auth endpoints). */
  noRetry?: boolean;
}

export async function apiFetch<T>(
  path: string,
  opts: RequestOptions = {},
): Promise<T> {
  const { body, form, noRetry, headers, ...rest } = opts;

  const doFetch = () => {
    const init: RequestInit = {
      ...rest,
      headers: authHeaders(headers),
      // Include the refresh-token cookie on every request — the backend
      // only reads it on /auth/refresh and /auth/logout, but sending it
      // uniformly avoids special-casing those paths.
      credentials: "include",
    };
    if (form) {
      init.body = form;
    } else if (body !== undefined) {
      init.body = JSON.stringify(body);
      (init.headers as Record<string, string>)["Content-Type"] =
        "application/json";
    }
    // A GET/HEAD request can't carry a body — fetch() throws synchronously
    // ("Request with GET/HEAD method cannot have body") before any network
    // activity happens, which callers only see as a silently swallowed
    // rejection. Default to POST whenever a body is present and the caller
    // didn't specify a method, so forgetting `method: "POST"` can't produce
    // that failure mode again.
    if (init.body !== undefined && !init.method) {
      init.method = "POST";
    }
    return trackedFetch(`${API_BASE}${path}`, init);
  };

  let res = await doFetch();
  if (res.status === 401 && !noRetry) {
    const ok = await tryRefresh();
    if (ok) res = await doFetch();
    else {
      tokenStore.clear();
      if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login"))
        window.location.href = "/login";
    }
  }

  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") ?? "";
  if (ct.includes("application/json")) return (await res.json()) as T;
  return (await res.text()) as unknown as T;
}

/** Fetch binary content to hold in memory (a document the page draws itself). */
export async function apiBytes(path: string): Promise<ArrayBuffer> {
  let res = await trackedFetch(`${API_BASE}${path}`, {
    headers: authHeaders(),
    credentials: "include",
  });
  if (res.status === 401) {
    const ok = await tryRefresh();
    if (ok)
      res = await trackedFetch(`${API_BASE}${path}`, {
        headers: authHeaders(),
        credentials: "include",
      });
  }
  if (!res.ok) throw await parseError(res);
  return res.arrayBuffer();
}

/** Trigger a browser download for binary endpoints (file download, XLSX export). */
export async function apiDownload(path: string, fallbackName = "download") {
  let res = await trackedFetch(`${API_BASE}${path}`, {
    headers: authHeaders(),
    credentials: "include",
  });
  if (res.status === 401) {
    const ok = await tryRefresh();
    if (ok)
      res = await trackedFetch(`${API_BASE}${path}`, {
        headers: authHeaders(),
        credentials: "include",
      });
  }
  if (!res.ok) throw await parseError(res);
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const match = /filename="?([^"]+)"?/.exec(disposition);
  const name = match?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** Fetch a binary endpoint as a Blob (inline viewers); same auth/refresh as apiDownload. */
export async function apiBlob(path: string): Promise<Blob> {
  const get = () => trackedFetch(`${API_BASE}${path}`, { headers: authHeaders(), credentials: "include" });
  let res = await get();
  if (res.status === 401 && (await tryRefresh())) res = await get();
  if (!res.ok) throw await parseError(res);
  return res.blob();
}

export interface StreamCallbacks {
  /** `id` is the server's event id (SSE `id:` line) when it sent one. */
  onEvent: (event: string, data: Record<string, unknown>, id?: string) => void;
  onError?: (err: Error) => void;
  onClose?: () => void;
}

/**
 * Consume a text/event-stream response (POST with a JSON body, or GET when
 * `body` is null). Returns an abort fn. Used by Ask Aegis: sending a message,
 * resuming after a confirmation, and watching an answer in progress.
 */
export async function apiStream(
  path: string,
  body: unknown,
  cb: StreamCallbacks,
): Promise<() => void> {
  const controller = new AbortController();
  const isGet = body === null;
  const request = () =>
    fetch(`${API_BASE}${path}`, {
      method: isGet ? "GET" : "POST",
      headers: isGet
        ? authHeaders({ Accept: "text/event-stream" })
        : authHeaders({ "Content-Type": "application/json" }),
      body: isGet ? undefined : JSON.stringify(body ?? {}),
      credentials: "include",
      signal: controller.signal,
    });
  (async () => {
    try {
      let res = await request();
      connectionMonitor.serverAnswered();
      if (res.status === 401) {
        const ok = await tryRefresh();
        if (ok) res = await request();
      }
      if (!res.ok || !res.body) {
        cb.onError?.(await parseError(res));
        cb.onClose?.();
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split(/\r?\n\r?\n/);
        buffer = chunks.pop() ?? "";
        for (const chunk of chunks) {
          let eventName = "message";
          let eventId: string | undefined;
          const dataLines: string[] = [];
          for (const line of chunk.split(/\r?\n/)) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("id:")) eventId = line.slice(3).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue; // e.g. ": keep-alive" comments
          const raw = dataLines.join("\n");
          let parsed: Record<string, unknown> = {};
          try {
            parsed = JSON.parse(raw);
          } catch {
            parsed = { raw };
          }
          cb.onEvent(eventName, parsed, eventId);
        }
      }
      cb.onClose?.();
    } catch (err) {
      if (isNetworkFailure(err)) connectionMonitor.serverNotAnswering();
      if ((err as Error).name !== "AbortError")
        cb.onError?.(err as Error);
      cb.onClose?.();
    }
  })();
  return () => controller.abort();
}
