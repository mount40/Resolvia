/** Shared reactive state: session, theme, toasts and the hash route. */

import { api, setToken } from './api.js';

/* ------------------------------------------------------------------ */
/* Session                                                             */
/* ------------------------------------------------------------------ */

export const session = $state({
  user: null,
  permissions: [],
  loading: true,
  error: null
});

export function can(permission) {
  return session.permissions.includes(permission);
}

export async function refreshSession() {
  session.loading = true;
  try {
    const data = await api.session();
    session.user = data.user;
    session.permissions = data.permissions;
    session.error = null;
  } catch (error) {
    session.user = null;
    session.permissions = [];
    // A 401 here just means "not signed in", which is not an error to show.
    session.error = error?.status === 401 ? null : error?.message ?? null;
    if (error?.status === 401) setToken(null);
  } finally {
    session.loading = false;
  }
}

export async function signIn(email, password) {
  const data = await api.login(email, password);
  setToken(data.token);
  session.user = data.session.user;
  session.permissions = data.session.permissions;
  session.error = null;
  return data.session.user;
}

export async function signOut() {
  try {
    await api.logout();
  } finally {
    setToken(null);
    session.user = null;
    session.permissions = [];
    navigate('/admin');
  }
}

/* ------------------------------------------------------------------ */
/* Theme                                                               */
/* ------------------------------------------------------------------ */

const THEME_KEY = 'resolvia.theme';

function storedTheme() {
  try {
    return localStorage.getItem(THEME_KEY) || 'system';
  } catch {
    return 'system';
  }
}

export const theme = $state({ value: storedTheme() });

export function applyTheme(next) {
  theme.value = next;
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    /* storage may be unavailable; the DOM attribute below still applies */
  }
  const root = document.documentElement;
  if (next === 'system') root.removeAttribute('data-theme');
  else root.setAttribute('data-theme', next);
}

export function initTheme() {
  applyTheme(theme.value);
}

/* ------------------------------------------------------------------ */
/* Toasts                                                              */
/* ------------------------------------------------------------------ */

export const toasts = $state({ items: [] });

let toastSeq = 0;

export function toast(message, kind = 'good', ttl = 4200) {
  const id = ++toastSeq;
  toasts.items = [...toasts.items, { id, message, kind }];
  if (ttl) setTimeout(() => dismissToast(id), ttl);
  return id;
}

export function dismissToast(id) {
  toasts.items = toasts.items.filter((item) => item.id !== id);
}

export const notifyError = (error) =>
  toast(error?.message ?? 'Something went wrong.', 'crit', 7000);

/* ------------------------------------------------------------------ */
/* Hash router                                                         */
/* ------------------------------------------------------------------ */

function currentPath() {
  const raw = window.location.hash.replace(/^#/, '');
  return raw || '/';
}

export const route = $state({ path: currentPath() });

export function navigate(path) {
  if (currentPath() === path) return;
  window.location.hash = path;
}

export function initRouter() {
  const sync = () => {
    route.path = currentPath();
    window.scrollTo({ top: 0 });
  };
  window.addEventListener('hashchange', sync);
  sync();
}

/** Match "/admin/cases/:id" style patterns. Returns params, or null. */
export function match(pattern, path) {
  const patternParts = pattern.split('/').filter(Boolean);
  const pathParts = path.split('/').filter(Boolean);
  if (patternParts.length !== pathParts.length) return null;
  const params = {};
  for (let i = 0; i < patternParts.length; i += 1) {
    const expected = patternParts[i];
    if (expected.startsWith(':')) params[expected.slice(1)] = decodeURIComponent(pathParts[i]);
    else if (expected !== pathParts[i]) return null;
  }
  return params;
}
