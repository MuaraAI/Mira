"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

export function getApiBase(): string {
  const envUrl =
    process.env.NEXT_PUBLIC_API_URL || process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!envUrl) {
    throw new ApiError(
      "CONFIG_MISSING",
      "Variabel lingkungan NEXT_PUBLIC_API_URL belum disetel. Harap atur di file .env.local atau Vercel Project Settings.",
      0
    );
  }
  return envUrl.replace(/\/+$/, "");
}

export class ApiError extends Error {
  code: string;
  status: number;
  /** Detik sampai boleh mencoba lagi (dikirim server saat IP diblokir sementara). */
  retryAfter?: number;
  /** Nama field input yang salah, dipakai untuk menandai/menggetarkan input terkait. */
  fields?: string[];
  constructor(
    code: string,
    message: string,
    status: number,
    retryAfter?: number,
    fields?: string[]
  ) {
    super(message);
    this.code = code;
    this.status = status;
    this.retryAfter = retryAfter;
    this.fields = fields;
  }
}

interface EnvelopeError {
  code?: string;
  message?: string;
  retry_after?: number;
  fields?: string[];
  captcha_hosts?: string[];
}

interface EnvelopePayload {
  success?: boolean;
  data?: unknown;
  detail?: { error?: EnvelopeError };
  error?: EnvelopeError;
}

export function readSessionToken(): string | null {
  if (typeof window === "undefined") return null;
  let local: string | null = null;
  try {
    local = localStorage.getItem("ubsi_session_token");
  } catch {}
  if (local) return local;
  try {
    const session = sessionStorage.getItem("ubsi_session_token");
    if (session) {
      try {
        localStorage.setItem("ubsi_session_token", session);
      } catch {}
      return session;
    }
  } catch {}
  return null;
}

export function writeSessionToken(token: string): void {
  if (typeof window === "undefined" || !token) return;
  try {
    localStorage.setItem("ubsi_session_token", token);
  } catch {}
  try {
    sessionStorage.setItem("ubsi_session_token", token);
  } catch {}
}

export function clearSessionToken(): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.removeItem("ubsi_session_token");
  } catch {}
  try {
    sessionStorage.removeItem("ubsi_session_token");
  } catch {}
  clearApiCache();
}

export async function apiFetch<T>(
  path: string,
  init?: Omit<RequestInit, "body"> & { json?: unknown; form?: FormData }
): Promise<T> {
  const base = getApiBase();
  const token = readSessionToken();
  const { json, form, ...rest } = init ?? {};
  const method = rest.method ?? (json !== undefined || form !== undefined ? "POST" : "GET");
  const request = () =>
    fetch(`${base}${path}`, {
      ...rest,
      method,
      credentials: "include",
      cache: "no-store",
      headers: {
        ...(json !== undefined ? { "Content-Type": "application/json" } : {}),
        // Ambient cookie auth di backend hanya aktif untuk request dashboard;
        // GET pun wajib membawa penanda ini agar sesi cookie tidak teraba.
        "X-Requested-With": "dashboard",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...rest.headers,
      },
      body: json !== undefined ? JSON.stringify(json) : form,
    });

  // Jaringan HP sering putus sesaat: permintaan baca (GET) dicoba ulang dua kali sebelum dianggap gagal.
  let res: Response | null = null;
  for (let attempt = 0; attempt < (method === "GET" ? 3 : 1) && !res; attempt++) {
    try {
      res = await request();
    } catch {
      if (attempt === 2 || method !== "GET") break;
      await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
    }
  }
  if (!res) {
    throw new ApiError("NETWORK_ERROR", "Tidak bisa terhubung ke server. Cek koneksi internetmu lalu coba lagi.", 0);
  }

  let payload: EnvelopePayload | null = null;
  try {
    payload = (await res.json()) as EnvelopePayload;
  } catch {
    payload = null;
  }

  // Penolakan kampus (mis. kuesioner REJECTED) datang sebagai HTTP 200 dengan `success: false` tanpa `data`.
  if (!res.ok || payload?.success === false) {
    const err = payload?.detail?.error ?? payload?.error;
    throw new ApiError(
      err?.code ?? `HTTP_${res.status}`,
      err?.message ?? `Permintaan gagal dengan status ${res.status}.`,
      res.status,
      typeof err?.retry_after === "number" ? err.retry_after : undefined,
      Array.isArray(err?.fields) ? err.fields : undefined
    );
  }
  return payload?.data as T;
}

/** Ambil berkas sebagai Blob (dipakai unduhan, pratinjau, dan ringkasan PDF). */
export interface BlobResult {
  blob: Blob;
  filename: string;
  etag: string | null;
  /** Server menjawab 304: berkas sama dengan salinan yang dikirim lewat `etag`. */
  notModified: boolean;
}

export async function apiBlob(
  path: string,
  defaultFilename = "berkas.pdf",
  options?: { etag?: string | null }
): Promise<BlobResult> {
  const base = getApiBase();
  const token = readSessionToken();
  const fullUrl = path.startsWith("http") ? path : `${base}${path}`;
  let isTrustedOrigin = !path.startsWith("http");
  if (path.startsWith("http")) {
    try {
      isTrustedOrigin = new URL(fullUrl).origin === new URL(base).origin;
    } catch {
      isTrustedOrigin = false;
    }
  }

  let res: Response;
  try {
    res = await fetch(fullUrl, {
      method: "GET",
      credentials: isTrustedOrigin ? "include" : "omit",
      headers: {
        ...(isTrustedOrigin ? { "X-Requested-With": "dashboard" } : {}),
        ...(isTrustedOrigin && token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options?.etag ? { "If-None-Match": options.etag } : {}),
      },
    });
  } catch {
    throw new ApiError(
      "NETWORK_ERROR",
      "Tidak bisa terhubung ke server. Cek koneksi internetmu lalu coba lagi.",
      0
    );
  }

  if (res.status === 304) {
    return { blob: new Blob(), filename: defaultFilename, etag: options?.etag ?? null, notModified: true };
  }

  if (!res.ok) {
    let errMsg = `Gagal mengunduh berkas (HTTP ${res.status})`;
    try {
      const errPayload = await res.json();
      const err = errPayload?.detail?.error ?? errPayload?.error;
      if (err?.message) errMsg = err.message;
    } catch {}
    throw new ApiError(`HTTP_${res.status}`, errMsg, res.status);
  }

  let filename = defaultFilename;
  const disposition = res.headers.get("content-disposition");
  if (disposition && disposition.includes("filename=")) {
    const match = disposition.match(/filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/);
    if (match && match[1]) {
      filename = match[1].replace(/['"]/g, "").trim();
    }
  }

  return { blob: await res.blob(), filename, etag: res.headers.get("etag"), notModified: false };
}

/** Simpan Blob ke perangkat sebagai berkas unduhan. */
export function saveBlob(blob: Blob, filename: string) {
  const blobUrl = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(blobUrl);
}

export async function apiDownload(
  path: string,
  defaultFilename = "berkas.pdf"
): Promise<void> {
  const { blob, filename } = await apiBlob(path, defaultFilename);
  saveBlob(blob, filename);
}

interface ApiState<T> {
  data: T | null;
  loading: boolean;
  error: ApiError | null;
  /** Path milik `data`; mencegah data mapel lama tampil saat path berganti. */
  path: string;
}

interface CacheEntry<T> {
  data: T;
  timestamp: number;
}

const memoryCache = new Map<string, CacheEntry<unknown>>();
const DEFAULT_TTL_MS = 3 * 60 * 1000; // 3 menit cache RAM di browser
export const PERSIST_PREFIX = "mira_api_cache:";

// Batas jumlah path: tiap halaman/filter (Berita, E-Journal, ...) membuat kunci baru.
const MEMORY_CACHE_LIMIT = 120;

// GET yang sama dan sedang berjalan dipakai bersama (shell + halaman sama-sama minta auth/me).
const inflight = new Map<string, Promise<unknown>>();
function sharedFetch<T>(path: string): Promise<T> {
  let pending = inflight.get(path) as Promise<T> | undefined;
  if (!pending) {
    pending = apiFetch<T>(path).finally(() => {
      // clearApiCache bisa sudah membuat permintaan baru untuk path yang sama.
      if (inflight.get(path) === pending) inflight.delete(path);
    });
    inflight.set(path, pending);
  }
  return pending;
}
// focus + visibilitychange datang beruntun; data semuda ini tidak perlu diambil ulang.
const MIN_REFRESH_GAP_MS = 15_000;

/** Simpan ke cache RAM dengan urutan LRU (path terbaru dipindah ke belakang). */
export function setApiCache<T>(path: string, data: T) {
  memoryCache.delete(path);
  memoryCache.set(path, { data, timestamp: Date.now() });
  while (memoryCache.size > MEMORY_CACHE_LIMIT) memoryCache.delete(memoryCache.keys().next().value as string);
}

/** Cache sesi di perangkat (sessionStorage): tampilan instan saat navigasi, dibersihkan saat sesi/tab ditutup. */
function readPersisted<T>(path: string, maxAgeMs: number): CacheEntry<T> | null {
  if (typeof window === "undefined" || !maxAgeMs) return null;
  try {
    const raw = sessionStorage.getItem(PERSIST_PREFIX + path);
    if (!raw) return null;
    const entry = JSON.parse(raw) as CacheEntry<T>;
    return Date.now() - entry.timestamp < maxAgeMs ? entry : null;
  } catch {
    return null;
  }
}

function writePersisted<T>(path: string, data: T) {
  try {
    sessionStorage.setItem(PERSIST_PREFIX + path, JSON.stringify({ data, timestamp: Date.now() }));
  } catch {
    /* penyimpanan penuh/diblokir: cache perangkat hanya bonus */
  }
}

export function clearApiCache(pathPrefix?: string) {
  inflight.clear();
  if (!pathPrefix) {
    memoryCache.clear();
  } else {
    for (const key of Array.from(memoryCache.keys())) {
      if (key.startsWith(pathPrefix)) memoryCache.delete(key);
    }
  }
  if (typeof window === "undefined") return;
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const key = sessionStorage.key(i);
      if (key?.startsWith(PERSIST_PREFIX + (pathPrefix ?? ""))) sessionStorage.removeItem(key);
    }
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (key?.startsWith(PERSIST_PREFIX + (pathPrefix ?? ""))) localStorage.removeItem(key);
    }
  } catch {}
}

/**
 * Endpoint SIAKAD hanya sah setelah user menautkan akun. Cache dari sesi lama
 * (saat masih tertaut) tidak boleh menutupi 401 terbaru, karena UI akan
 * menampilkan angka yang tidak lagi bisa diambil.
 */
function isSiakadPath(path: string) {
  return path.startsWith("/v1/studentv2/");
}

/** Drop semua cache (memori + perangkat) untuk satu path saat sumbernya menolak. */
function dropCached(path: string) {
  memoryCache.delete(path);
  if (typeof window === "undefined") return;
  try {
    sessionStorage.removeItem(PERSIST_PREFIX + path);
    localStorage.removeItem(PERSIST_PREFIX + path);
  } catch {
    /* penyimpanan diblokir: cache memori sudah dibuang */
  }
}

function initialState<T>(path: string, ttl: number, skipCache: boolean, persistMs: number): ApiState<T> {
  if (!path) return { data: null, loading: false, error: null, path };
  if (!skipCache && typeof window !== "undefined") {
    const cached = memoryCache.get(path) as CacheEntry<T> | undefined;
    if (cached && Date.now() - cached.timestamp < ttl) return { data: cached.data, loading: false, error: null, path };
    const persisted = readPersisted<T>(path, persistMs);
    if (persisted) return { data: persisted.data, loading: false, error: null, path };
  }
  return { data: null, loading: true, error: null, path };
}

export function useApi<T>(
  path: string,
  options?: { ttlMs?: number; skipCache?: boolean; refreshMs?: number | null; persistMs?: number }
) {
  const ttl = options?.ttlMs ?? DEFAULT_TTL_MS;
  const skipCache = options?.skipCache ?? false;
  const persistMs = options?.persistMs ?? 0;
  // Default: silent-refresh tiap 120 detik, stop saat tab hidden, langsung
  // refresh saat tab kembali. Halaman yang butuh real-time (presensi) override
  // sendiri. 60 detik untuk semua hook membuat banyak tab di NAT kampus yang
  // sama mudah menabrak limit 60/menit/IP.
  const refreshMs = options?.refreshMs !== undefined ? options.refreshMs : 120_000;

  const [state, setState] = useState<ApiState<T>>(() => initialState<T>(path, ttl, skipCache, persistMs));
  const [tick, setTick] = useState(0);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  // Sedang memuat data terbaru di belakang layar sementara data lama (cache) tetap tampil.
  const [revalidating, setRevalidating] = useState(false);

  useEffect(() => {
    let alive = true;

    if (!path) {
      setState({ data: null, loading: false, error: null, path });
      setRevalidating(false);
      return;
    }

    const cached = memoryCache.get(path) as CacheEntry<T> | undefined;
    const isFresh = cached && Date.now() - cached.timestamp < ttl;

    // Jika sudah ada cache valid dan bukan dipicu reload() manual (tick === 0), pakai cache langsung
    if (!skipCache && isFresh && tick === 0) {
      setState((s) => (s.data === cached.data && s.path === path ? s : { data: cached.data, loading: false, error: null, path }));
      setRevalidating(false);
      return;
    }

    // Data yang sudah tampil untuk path INI tetap tampil (tanpa layar loading); path baru tanpa cache = loading.
    setState((s) => {
      if (s.path === path && s.data !== null) return { ...s, error: null };
      const fallback = (skipCache ? null : cached) ?? (skipCache ? null : readPersisted<T>(path, persistMs));
      return fallback ? { data: fallback.data, loading: false, error: null, path } : { data: null, loading: true, error: null, path };
    });
    setRevalidating(true);

    // reload() manual (tick > 0) selalu request baru, mis. setelah ganti akun.
    (tick === 0 ? sharedFetch<T>(path) : apiFetch<T>(path))
      .then((data) => {
        if (!alive) return;
        setApiCache(path, data);
        if (persistMs) writePersisted(path, data);
        setUpdatedAt(new Date());
        setState((prev) =>
          prev.path === path && prev.data !== null && JSON.stringify(prev.data) === JSON.stringify(data)
            ? { ...prev, loading: false, error: null }
            : { data, loading: false, error: null, path }
        );
      })
      .catch((error: ApiError) => {
        if (!alive) return;
        // SIAKAD menolak (belum tertaut / kredensial dilepas): cache lama tidak
        // lagi sah. Buang, lalu tampilkan keadaan error supaya UI bisa menawarkan
        // tautan, bukan menyajikan angka dari sesi sebelumnya.
        if (isSiakadPath(path) && (error.status === 401 || error.status === 403)) {
          dropCached(path);
          setState({ data: null, loading: false, error, path });
          return;
        }
        // Ada data lama untuk path ini: tetap tampilkan, jangan ganti dengan layar error.
        setState((s) => (s.path === path && s.data !== null ? { ...s, loading: false } : { ...s, loading: false, error, path }));
      })
      .finally(() => alive && setRevalidating(false));

    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tick, ttl, skipCache, persistMs]);

  // Pembaruan senyap berkala (real-time): tanpa layar loading, data lama tetap tampil sampai data baru tiba.
  // Berhenti saat tab tidak terlihat dan langsung menyegarkan saat tab kembali aktif.
  useEffect(() => {
    if (!path || !refreshMs) return;
    let alive = true;
    let busy = false;
    const refresh = () => {
      if (busy || document.visibilityState === "hidden") return;
      const last = memoryCache.get(path);
      if (last && Date.now() - last.timestamp < Math.min(MIN_REFRESH_GAP_MS, refreshMs / 2)) return; // presensi 10 dtk tetap real-time
      busy = true;
      sharedFetch<T>(path)
        .then((data) => {
          if (!alive) return;
          setApiCache(path, data);
          if (persistMs) writePersisted(path, data);
          setUpdatedAt(new Date());
          // Data sama dengan sebelumnya: jangan render ulang halaman.
          setState((prev) =>
            prev.path === path && prev.data !== null && JSON.stringify(prev.data) === JSON.stringify(data)
              ? prev
              : { data, loading: false, error: null, path }
          );
        })
        .catch((error: ApiError) => {
          if (!alive) return;
          if (isSiakadPath(path) && (error.status === 401 || error.status === 403)) {
            dropCached(path);
            setState({ data: null, loading: false, error, path });
            return;
          }
          /* gagal sesaat: biarkan data terakhir tetap tampil */
        })
        .finally(() => {
          busy = false;
        });
    };
    const timer = window.setInterval(refresh, refreshMs);
    const onVisible = () => document.visibilityState === "visible" && refresh();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      alive = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [path, refreshMs, persistMs]);

  const reload = useCallback(() => {
    memoryCache.delete(path);
    setTick((t) => t + 1);
  }, [path]);

  // Data milik path lain (path baru saja berganti, render sebelum efek berjalan) tidak pernah dikembalikan.
  const own = state.path === path;
  return {
    data: own ? state.data : null,
    loading: own ? state.loading : Boolean(path),
    error: own ? state.error : null,
    reload,
    updatedAt,
    revalidating,
  };
}

export interface AuthMeResponse {
  nim: string | null;
  auth_type?: string;
  identity?: string;
  systems?: {
    siakad: boolean;
    mybest: boolean;
  };
  links?: { siakad?: { status?: string | null } };
}

const AUTH_ME_CHANGED_EVENT = "mira:auth-me-changed";

export function notifyAuthChanged() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(AUTH_ME_CHANGED_EVENT));
  }
}

export function useRequireSession() {
  const router = useRouter();
  const { data, loading, error, reload } = useApi<AuthMeResponse>(
    "/v1/auth/me"
  );

  useEffect(() => {
    const onAuthChanged = () => reload();
    window.addEventListener(AUTH_ME_CHANGED_EVENT, onAuthChanged);
    return () => window.removeEventListener(AUTH_ME_CHANGED_EVENT, onAuthChanged);
  }, [reload]);

  useEffect(() => {
    // Hanya redirect ke login jika request sudah SELESAI (bukan sedang loading)
    // dan backend secara eksplisit mengembalikan 401 Unauthorized / 403 Forbidden.
    if (!loading && error && (error.status === 401 || error.status === 403)) {
      clearApiCache();
      clearSessionToken();
      router.replace("/login");
    }
  }, [loading, error, router]);

  return {
    nim: data?.nim ?? null,
    authType: data?.auth_type ?? null,
    systems: data?.systems ?? { siakad: false, mybest: false },
    hasSiakad: Boolean(data?.systems?.siakad),
    hasMybest: Boolean(data?.systems?.mybest),
    checking: loading,
    authed: !loading && !error,
    error,
    reload,
  };
}
