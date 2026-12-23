import { config } from './config.js';

const USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36';

export class MiraError extends Error {
  constructor(message, { code, status, retryAfter, cause } = {}) {
    super(message);
    this.name = 'MiraError';
    this.code = code;
    this.status = status;
    this.retryAfter = retryAfter;
    this.cause = cause;
  }
}

async function rawRequest(method, path, { query, body, timeoutMs = 45000 } = {}) {
  const url = new URL(config.miraBaseUrl + path);
  for (const [key, value] of Object.entries(query || {})) {
    if (value !== undefined && value !== null && value !== '') {
      url.searchParams.set(key, String(value));
    }
  }

  const headers = {
    Authorization: `Bearer ${config.miraKey}`,
    Accept: 'application/json',
    'User-Agent': USER_AGENT,
  };
  const init = { method, headers, signal: AbortSignal.timeout(timeoutMs) };
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    throw new MiraError(`Mira tidak dapat dihubungi: ${error.message}`, { code: 'NETWORK', cause: error });
  }

  const text = await response.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }

  if (response.status === 429 || json?.error?.code === 'RATE_LIMITED') {
    const retryAfter = Number(response.headers.get('retry-after'))
      || Number(json?.error?.retry_after)
      || 60;
    throw new MiraError(json?.error?.message || 'Rate limit Mira', {
      code: 'RATE_LIMITED',
      status: 429,
      retryAfter,
    });
  }

  if (!response.ok) {
    const detail = json?.error || json?.detail?.error || json?.detail || json;
    const message = typeof detail === 'string'
      ? detail
      : detail?.message || `HTTP ${response.status}`;
    const code = typeof detail === 'object' ? detail?.code : undefined;
    throw new MiraError(message, { code: code || `HTTP_${response.status}`, status: response.status });
  }

  if (json && json.success === false) {
    const error = json.error || {};
    throw new MiraError(error.message || 'Request Mira gagal', {
      code: error.code,
      status: response.status,
    });
  }

  return json;
}

export async function get(path, query) {
  const json = await rawRequest('GET', path, { query });
  return json?.data;
}

export async function post(path, query, body) {
  const json = await rawRequest('POST', path, { query, body });
  return json?.data;
}
