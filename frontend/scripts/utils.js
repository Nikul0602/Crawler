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
