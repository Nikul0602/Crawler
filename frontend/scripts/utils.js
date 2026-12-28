// Shared, XSS-safe rendering helpers. Load BEFORE page-specific scripts.

function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
}

// Only http(s) URLs are allowed in href/src; anything else becomes '#'.
function safeUrl(url) {
    try {
        const u = new URL(url);
        return (u.protocol === 'http:' || u.protocol === 'https:') ? u.href : '#';
    } catch {
        return '#';
    }
}

function setSafeText(el, text) {
    el.textContent = text ?? '';
}

function setSafeLink(el, url, text) {
    el.href = safeUrl(url);
    el.textContent = text ?? url ?? '';
    if (el.target === '_blank') el.rel = 'noopener noreferrer';
}

// ── Indian Standard Time helpers ──────────────────────────────────────────
const IST_TZ = 'Asia/Kolkata';

// Human-readable IST rendering of a UTC/ISO timestamp.
function formatIST(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleString('en-IN', {
        timeZone: IST_TZ, day: '2-digit', month: 'short', year: 'numeric',
        hour: '2-digit', minute: '2-digit', hour12: true
    }) + ' IST';
}

// Convert a UTC/ISO timestamp (or Date) to an IST `YYYY-MM-DDTHH:MM`
// string for <input type="datetime-local">, independent of browser timezone.
function toISTInputValue(value) {
    const d = value instanceof Date ? value : new Date(value);
    if (isNaN(d.getTime())) return '';
    const parts = {};
    new Intl.DateTimeFormat('en-GB', {
        timeZone: IST_TZ, year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    }).formatToParts(d).forEach(p => { parts[p.type] = p.value; });
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

// ── HTTP API & Error Handling (F3) ─────────────────────────────────────────

class ApiError extends Error {
    constructor(message, status = 0, data = null, fields = {}) {
        super(message);
        this.name = 'ApiError';
        this.status = status;
        this.data = data;
        this.detail = data && data.detail !== undefined ? data.detail : null;
        this.fields = fields || {};
        this.isValidationError = status === 422;
    }
}

async function apiFetch(url, options = {}) {
    const opts = { ...options };
    opts.headers = { ...(opts.headers || {}) };
    if (!opts.headers['X-Requested-With']) {
        opts.headers['X-Requested-With'] = 'XMLHttpRequest';
    }
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData) && !(opts.body instanceof Blob)) {
        if (!opts.headers['Content-Type']) {
            opts.headers['Content-Type'] = 'application/json';
        }
        opts.body = JSON.stringify(opts.body);
    }
    opts.credentials = opts.credentials || 'same-origin';

    let res;
    try {
        res = await fetch(url, opts);
    } catch (err) {
        throw new ApiError(err.message || 'Network error', 0, null);
    }

    if (res.status === 401) {
        if (typeof window !== 'undefined' && window.location && window.location.pathname !== '/login') {
            if (!window.__crawlmasterReadOnlyDemo) {
                window.location.href = '/login';
                return null;
            }
        }
    }

    if (!res.ok) {
        let data = null;
        let message = `Request failed (HTTP ${res.status})`;
        const fields = {};
        try {
            const contentType = res.headers.get('content-type') || '';
            if (contentType.includes('application/json')) {
                data = await res.json();
                if (data && data.detail !== undefined) {
                    if (typeof data.detail === 'string') {
                        message = data.detail;
                    } else if (Array.isArray(data.detail)) {
                        // FastAPI 422 validation error array
                        message = data.detail.map(item => {
                            const fieldName = Array.isArray(item.loc)
                                ? item.loc.filter(k => k !== 'body').join('.')
                                : (item.loc || '');
                            if (fieldName) fields[fieldName] = item.msg;
                            return fieldName ? `${fieldName}: ${item.msg}` : item.msg;
                        }).join('; ');
                    } else {
                        message = JSON.stringify(data.detail);
                    }
                }
            } else {
                const text = await res.text();
                if (text) message = text;
            }
        } catch (_) {
            // keep default fallback message
        }
        throw new ApiError(message, res.status, data, fields);
    }

    if (res.status === 204) return null;
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
        return await res.json();
    }
    return await res.text();
}

// ── Read-Only Demo Banner ──────────────────────────────────────────────────

async function initDemoBanner() {
    if (typeof window === 'undefined' || window.location.pathname === '/login') return;
    try {
        const res = await fetch('/api/auth/status', { credentials: 'same-origin' });
        if (!res.ok) return;
        const status = await res.json();
        if (!status || !status.demo_mode || status.authenticated) return;
        window.__crawlmasterReadOnlyDemo = true;
        if (document.getElementById('demo-mode-banner')) return;
        const banner = document.createElement('div');
        banner.id = 'demo-mode-banner';
        banner.setAttribute('role', 'status');
        banner.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 16px;margin-bottom:16px;border-radius:8px;background:rgba(59,130,246,0.12);border:1px solid rgba(59,130,246,0.35);color:inherit;font-size:13px;';
        const text = document.createElement('span');
        text.textContent = 'Read-only demo mode — browse sample crawls and reports freely. Sign in to run crawls or edit settings.';
        const link = document.createElement('a');
        link.href = '/login';
        link.textContent = 'Sign in';
        link.style.cssText = 'font-weight:600;color:#2563eb;white-space:nowrap;text-decoration:none;';
        banner.appendChild(text);
        banner.appendChild(link);
        const target = document.querySelector('main.main-content') || document.body;
        target.insertBefore(banner, target.firstChild);
    } catch (_) {
        // non-fatal
    }
}

if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', initDemoBanner);
}

// ── Toast Notification Component ───────────────────────────────────────────

function getToastContainer() {
    let container = document.getElementById('toast-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'toast-container';
        container.className = 'toast-container';
        container.setAttribute('aria-live', 'polite');
        container.setAttribute('aria-atomic', 'true');
        document.body.appendChild(container);
    }
    return container;
}

function showToast(message, type = 'info', duration = 4000) {
    if (!message) return null;
    const container = getToastContainer();
    const toastEl = document.createElement('div');
    const typeClass = type === 'error' ? 'toast-error' :
                      type === 'success' ? 'toast-success' :
                      type === 'warning' ? 'toast-warning' : 'toast-info';
    toastEl.className = `toast ${typeClass}`;
    toastEl.setAttribute('role', type === 'error' ? 'alert' : 'status');

    const msgSpan = document.createElement('span');
    msgSpan.className = 'toast-message';
    msgSpan.textContent = String(message);
    toastEl.appendChild(msgSpan);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'toast-close';
    closeBtn.setAttribute('aria-label', 'Close notification');
    closeBtn.innerHTML = '&times;';
    closeBtn.addEventListener('click', () => dismiss());
    toastEl.appendChild(closeBtn);

    function dismiss() {
        toastEl.classList.remove('visible');
        setTimeout(() => toastEl.remove(), 250);
    }

    container.appendChild(toastEl);
    requestAnimationFrame(() => toastEl.classList.add('visible'));

    if (duration > 0) {
        setTimeout(dismiss, duration);
    }
    return toastEl;
}

// Short alias per plan F3
function toast(type, msg) {
    return showToast(msg, type);
}

// ── Form Field Error Helpers ───────────────────────────────────────────────

function setFieldError(inputEl, message) {
    if (!inputEl) return;
    inputEl.classList.add('input-error');
    inputEl.setAttribute('aria-invalid', 'true');
    const parent = inputEl.parentElement || inputEl;
    let errorEl = parent.querySelector('.field-error-msg');
    if (!errorEl) {
        errorEl = document.createElement('div');
        errorEl.className = 'field-error-msg';
        errorEl.setAttribute('role', 'alert');
        parent.appendChild(errorEl);
    }
    errorEl.textContent = message || '';
    errorEl.hidden = !message;
}

function clearFieldError(inputEl) {
    if (!inputEl) return;
    inputEl.classList.remove('input-error');
    inputEl.removeAttribute('aria-invalid');
    const parent = inputEl.parentElement || inputEl;
    const errorEl = parent.querySelector('.field-error-msg');
    if (errorEl) {
        errorEl.textContent = '';
        errorEl.hidden = true;
    }
}

function clearFormErrors(formEl) {
    if (!formEl) return;
    formEl.querySelectorAll('.input-error').forEach(el => {
        el.classList.remove('input-error');
        el.removeAttribute('aria-invalid');
    });
    formEl.querySelectorAll('.field-error-msg').forEach(el => {
        el.textContent = '';
        el.hidden = true;
    });
}
