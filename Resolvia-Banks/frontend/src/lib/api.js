/**
 * Thin client over the Resolvia API.
 *
 * Every request is same-origin: in development Vite proxies /api to the local
 * FastAPI process, and in a build the same process serves both. There is no
 * configurable base URL, so the UI cannot be pointed at a remote host by
 * accident.
 */

const TOKEN_KEY = 'resolvia.token';

/** Session token mirror. The cookie is the real credential; this lets the
 *  Authorization header work too, which keeps the API usable from curl. */
let token = readToken();

function readToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setToken(value) {
  token = value;
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* private window or blocked storage — the cookie still carries the session */
  }
}

export function getToken() {
  return token;
}

export class ApiError extends Error {
  constructor(status, message, payload) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

/** Turn FastAPI's validation payloads into one readable sentence. */
function describe(status, body) {
  if (!body) return `Request failed (${status}).`;
  const detail = body.detail ?? body;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const field = Array.isArray(item.loc) ? item.loc.at(-1) : null;
        const msg = (item.msg || 'is invalid').replace(/^Value error, /, '');
        return field ? `${field}: ${msg}` : msg;
      })
      .join(' · ');
  }
  return `Request failed (${status}).`;
}

async function request(method, path, { body, formData, signal } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: 'same-origin',
      signal,
      body: formData ?? (body !== undefined ? JSON.stringify(body) : undefined)
    });
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw new ApiError(
      0,
      'Cannot reach the Resolvia API. Is the backend running on 127.0.0.1:8000?',
      null
    );
  }

  if (response.status === 204) return null;

  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: text };
    }
  }

  if (!response.ok) {
    // The site-wide access gate expired or was never passed. The app bundle
    // itself sits behind it, so a reload lands on the passphrase page rather
    // than leaving the user staring at failing requests.
    if (response.status === 401 && payload?.gate) {
      window.location.reload();
    }
    throw new ApiError(response.status, describe(response.status, payload), payload);
  }
  return payload;
}

const get = (path, options) => request('GET', path, options);
const post = (path, body, options) => request('POST', path, { body, ...options });
const put = (path, body, options) => request('PUT', path, { body, ...options });
const del = (path, options) => request('DELETE', path, options);

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

export const api = {
  health: () => get('/api/health'),

  // --- public ---
  submitComplaint: (payload) => post('/api/public/complaints', payload),
  complaintStatus: (reference, email) =>
    get(`/api/public/complaints/${encodeURIComponent(reference)}${query({ email })}`),
  publicSamples: () => get('/api/public/samples'),
  publicRules: () => get('/api/public/rules'),

  // --- auth ---
  login: (email, password) => post('/api/auth/login', { email, password }),
  logout: () => post('/api/auth/logout'),
  session: () => get('/api/auth/session'),

  // --- cases ---
  listCases: (filters) => get(`/api/admin/cases${query(filters)}`),
  caseStats: () => get('/api/admin/cases/stats'),
  getCase: (id) => get(`/api/admin/cases/${encodeURIComponent(id)}`),
  createCase: (payload) => post('/api/admin/cases', payload),
  analyzeCase: (id, options) =>
    post(`/api/admin/cases/${encodeURIComponent(id)}/analyze`, undefined, options),
  saveDraft: (id, body) => put(`/api/admin/cases/${encodeURIComponent(id)}/draft`, { body }),
  approveCase: (id, body) =>
    post(`/api/admin/cases/${encodeURIComponent(id)}/approve`, { body, confirm: true }),
  requestChanges: (id, note) =>
    post(`/api/admin/cases/${encodeURIComponent(id)}/request-changes`, { note }),
  routeToCompliance: (id, note) =>
    post(`/api/admin/cases/${encodeURIComponent(id)}/route-compliance`, { note }),
  assignCase: (id, userId) =>
    post(`/api/admin/cases/${encodeURIComponent(id)}/assign`, { userId }),
  closeCase: (id, note) => post(`/api/admin/cases/${encodeURIComponent(id)}/close`, { note }),

  // --- policies ---
  listPolicies: (includeInactive = false) =>
    get(`/api/admin/policies${query({ include_inactive: includeInactive || undefined })}`),
  createPolicy: (payload) => post('/api/admin/policies', payload),
  updatePolicy: (id, payload) => put(`/api/admin/policies/${encodeURIComponent(id)}`, payload),
  retirePolicy: (id, hard = false) =>
    del(`/api/admin/policies/${encodeURIComponent(id)}${query({ hard: hard || undefined })}`),
  policyRevisions: (id) => get(`/api/admin/policies/${encodeURIComponent(id)}/revisions`),
  uploadPolicy: (file, title) => {
    const form = new FormData();
    form.append('file', file);
    if (title) form.append('title', title);
    return request('POST', '/api/admin/policies/upload', { formData: form });
  },

  // --- mail ---
  mailStatus: () => get('/api/admin/mail/status'),
  outbox: () => get('/api/admin/mail/outbox'),
  inbox: () => get('/api/admin/mail/inbox'),
  pollMail: () => post('/api/admin/mail/poll'),
  dropTestMail: (payload) => post('/api/admin/mail/maildrop', payload),
  approvalTemplate: (reference) =>
    get(`/api/admin/mail/approval-template${query({ reference })}`),

  // --- misc ---
  auditLog: (filters) => get(`/api/admin/audit${query(filters)}`),
  users: () => get('/api/admin/users'),
  adminSamples: () => get('/api/admin/samples'),
  systemStatus: () => get('/api/admin/status'),
  reloadRules: () => post('/api/admin/rules/reload')
};
