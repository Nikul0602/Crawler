// Schedules Page JavaScript
// Requires /static/scripts/utils.js (escapeHtml, safeUrl, formatIST, toISTInputValue).
function showToast(message, type = 'success') {
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(() => toast.classList.add('visible'), 10);
    setTimeout(() => {
        toast.classList.remove('visible');
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

// Small DOM builder: never interprets strings as HTML.
function el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(props).forEach(([key, value]) => {
        if (value === undefined || value === null) return;
        if (key === 'className') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key === 'style') node.style.cssText = value;
        else node.setAttribute(key, value);
    });
    (Array.isArray(children) ? children : [children]).forEach(child => {
        if (child === null || child === undefined || child === false) return;
        node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
}

// Static, trusted SVG icons (no dynamic data).
const ICONS = {
    run: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>',
    edit: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"></path><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"></path></svg>',
    del: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"></polyline><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path></svg>'
};

function iconButton(className, title, iconSvg) {
    const btn = el('button', { className: `action-btn ${className}`, title, type: 'button', 'aria-label': title });
    btn.innerHTML = iconSvg; // static constant only
    return btn;
}

const REFRESH_IDLE_MS = 15000;
const REFRESH_RUNNING_MS = 5000;

document.addEventListener('DOMContentLoaded', () => {
    // Theme toggle
    const themeToggle = document.getElementById('theme-toggle');
    if (themeToggle) {
        themeToggle.addEventListener('click', () => {
            const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
            document.documentElement.dataset.theme = next;
            localStorage.setItem('crawlmaster-theme', next);
        });
    }

    // State
    let allSchedules = [];
    let currentFilter = 'all';
    let refreshTimer = null;

    // Elements
    const tableBody = document.getElementById('schedules-table-body');
    const countAll = document.getElementById('count-all');
    const countActive = document.getElementById('count-active');
    const countPaused = document.getElementById('count-paused');
    const modal = document.getElementById('schedule-modal');
    const btnOpenModal = document.getElementById('btn-open-modal');
    const btnCancel = document.getElementById('btn-modal-cancel');
    const form = document.getElementById('schedule-form');
    const modalTitle = document.getElementById('modal-title');

    // Form inputs
    const schedId = document.getElementById('sched-id');
    const schedName = document.getElementById('sched-name');
    const schedUrl = document.getElementById('sched-url');
    const schedRunAt = document.getElementById('sched-run-at');
    const schedPages = document.getElementById('sched-pages');
    const schedDepth = document.getElementById('sched-depth');
    const schedNoRobots = document.getElementById('sched-norobots');

    btnOpenModal.addEventListener('click', () => {
        form.reset();
        schedId.value = '';
        modalTitle.textContent = 'New Crawl Schedule';
        // Default: top of the next hour + 1h, expressed in IST.
        const defaultRunAt = new Date(Date.now() + 60 * 60 * 1000);
        defaultRunAt.setUTCMinutes(defaultRunAt.getUTCMinutes() >= 30 ? 30 : 0, 0, 0);
        schedRunAt.value = toISTInputValue(defaultRunAt);
        modal.classList.add('active');
    });

    // The schedule form stays open until the user explicitly cancels it or
    // successfully saves it. Background schedule refreshes must not close it.
    const closeScheduleModal = () => modal.classList.remove('active');
    btnCancel.addEventListener('click', closeScheduleModal);

    // Pills filtering
    document.querySelectorAll('.pill').forEach(pill => {
        pill.addEventListener('click', () => {
            document.querySelectorAll('.pill').forEach(p => p.classList.remove('active-pill'));
            pill.classList.add('active-pill');
            currentFilter = pill.dataset.filter;
            renderSchedules();
        });
    });

    function scheduleNextRefresh() {
        clearTimeout(refreshTimer);
        const anyRunning = allSchedules.some(s => s.has_active_run);
        refreshTimer = setTimeout(loadSchedules, anyRunning ? REFRESH_RUNNING_MS : REFRESH_IDLE_MS);
    }

    async function loadSchedules() {
        try {
            const res = await fetch('/api/schedules');
            if (!res.ok) throw new Error('HTTP ' + res.status);
            const data = await res.json();
            allSchedules = Array.isArray(data) ? data : [];
            updateCounts();
            renderSchedules();
        } catch (e) {
            showToast('Failed to load schedules', 'error');
        } finally {
            scheduleNextRefresh();
        }
    }

    // Tabs depend ONLY on `enabled`. A running paused schedule stays in Paused.
    function updateCounts() {
        countAll.textContent = allSchedules.length;
        countActive.textContent = allSchedules.filter(s => s.enabled).length;
        countPaused.textContent = allSchedules.filter(s => !s.enabled).length;
    }

    function statusBadge(status) {
        if (!status || status === 'Running') return null;
        const ok = status === 'Completed';
        return el('span', {
            className: 'sched-status-badge',
            text: status,
            style: `background:${ok ? 'var(--soft-green)' : 'var(--soft-orange)'}; color:${ok ? 'var(--accent-green)' : 'var(--accent-orange)'};`
        });
    }

    function nextRunText(s) {
        if (s.needs_migration) return 'Needs migration';
        if (!s.enabled) return 'Paused';
        if (s.next_run_at) return formatIST(s.next_run_at);
        if (s.automatic_dispatched) return 'Done';
        return 'Pending';
    }

    function renderSchedules() {
        tableBody.replaceChildren();
        const filtered = allSchedules.filter(s => {
            if (currentFilter === 'active') return s.enabled;
            if (currentFilter === 'paused') return !s.enabled;
            return true;
        });

        if (filtered.length === 0) {
            tableBody.appendChild(el('tr', {}, el('td', {
                colspan: '6',
                style: 'text-align:center; padding:32px; color:var(--text-muted);',
                text: 'No schedules found. Click "New Schedule" to create one.'
            })));
            return;
        }

        filtered.forEach(s => tableBody.appendChild(buildRow(s)));
    }

    function buildRow(s) {
        const tr = el('tr', { 'data-schedule-id': s.id });

        // Schedule name + URL
        tr.appendChild(el('td', {}, [
            el('div', { className: 'sched-name', style: 'font-weight:600; font-size:14px;', text: s.name || 'Unnamed Schedule' }),
            el('div', { className: 'sched-url', style: 'font-size:12px; color:var(--text-muted); word-break:break-all;', text: s.url || '' })
        ]));

        // Type
        tr.appendChild(el('td', {}, s.needs_migration
            ? el('span', { className: 'frequency-badge sched-tag', title: 'Legacy recurring schedule — edit to set a one-time run', text: 'Legacy' })
            : el('span', { className: 'frequency-badge', text: 'One time' })));

        // Status: toggle + running badge
        const toggleInput = el('input', { type: 'checkbox', className: 'sched-toggle', 'aria-label': 'Enable schedule' });
        toggleInput.checked = !!s.enabled;
        const statusWrap = el('div', { className: 'sched-status-cell' }, [
            el('label', { className: 'toggle-switch' }, [toggleInput, el('span', { className: 'toggle-slider' })])
        ]);
        if (s.has_active_run) {
            statusWrap.appendChild(el('span', { className: 'running-badge', title: 'A crawl for this schedule is in progress' }, [
                el('span', { className: 'running-dot' }), 'Running'
            ]));
        }
        tr.appendChild(el('td', {}, statusWrap));

        // Next run
        tr.appendChild(el('td', { style: 'font-size:13px;', text: nextRunText(s) }));

        // Last run
        const lastTd = el('td', { style: 'font-size:13px;' });
        if (s.has_active_run) {
            lastTd.appendChild(el('span', { className: 'in-progress-text', text: '⏳ In progress…' }));
        } else {
            lastTd.appendChild(document.createTextNode(s.last_run_at ? formatIST(s.last_run_at) : 'Never'));
            const badge = statusBadge(s.last_run_status);
            if (badge) lastTd.appendChild(badge);
        }
        tr.appendChild(lastTd);

        // Actions
        const btnRun = iconButton('btn-run', s.has_active_run ? 'Already running' : 'Run Now', ICONS.run);
        btnRun.disabled = !!s.has_active_run;
        const btnEdit = iconButton('btn-edit', 'Edit', ICONS.edit);
        const btnDelete = iconButton('btn-delete', 'Delete', ICONS.del);
        tr.appendChild(el('td', {}, el('div', { className: 'table-actions' }, [btnRun, btnEdit, btnDelete])));

        toggleInput.addEventListener('change', async () => {
            toggleInput.disabled = true;
            try {
                const res = await fetch(`/api/schedules/${encodeURIComponent(s.id)}/toggle`, { method: 'POST' });
                if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Toggle failed');
                const updated = await res.json();
                showToast(`Schedule ${updated.enabled ? 'activated' : 'paused'}`);
            } catch (e) {
                showToast(e.message || 'Failed to toggle schedule', 'error');
            } finally {
                loadSchedules();
            }
        });

        btnRun.addEventListener('click', async () => {
            btnRun.disabled = true;
            try {
                const res = await fetch(`/api/schedules/${encodeURIComponent(s.id)}/run-now`, { method: 'POST' });
                if (res.ok) {
                    showToast(`Crawl triggered for "${s.name}"!`);
                } else {
                    const err = await res.json().catch(() => ({}));
                    showToast(res.status === 409
                        ? (err.detail || 'This schedule is already running')
                        : (err.detail || 'Failed to run schedule'), 'error');
                }
            } catch (e) {
                showToast('Network error triggering crawl', 'error');
            } finally {
                loadSchedules();
            }
        });

        btnEdit.addEventListener('click', () => {
            schedId.value = s.id;
            schedName.value = s.name || '';
            schedUrl.value = s.url || '';
            const runAtSource = s.run_at || s.next_run_at;
            schedRunAt.value = runAtSource ? toISTInputValue(runAtSource) : '';
            schedPages.value = s.config?.max_pages || 200;
            schedDepth.value = s.config?.max_depth || 5;
            schedNoRobots.checked = !!s.config?.no_robots;
            modalTitle.textContent = 'Edit Crawl Schedule';
            modal.classList.add('active');
        });

        btnDelete.addEventListener('click', async () => {
            if (!confirm(`Delete schedule "${s.name}"?`)) return;
            try {
                const response = await fetch(`/api/schedules/${encodeURIComponent(s.id)}?cancel_active=true`, { method: 'DELETE' });
                const result = await response.json();
                if (!response.ok) throw new Error(result.detail || 'Delete failed');
                showToast(result.cancellation_pending
                    ? 'Schedule deleted. Active crawl is stopping...'
                    : 'Schedule deleted');
                loadSchedules();
            } catch (e) {
                showToast(e.message || 'Failed to delete schedule', 'error');
            }
        });

        return tr;
    }

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        // datetime-local value is a naive wall-clock time; it is interpreted
        // as Indian Standard Time by the backend (never the browser timezone).
        const payload = {
            name: schedName.value.trim(),
            url: schedUrl.value.trim(),
            run_at_local: schedRunAt.value.slice(0, 16),
            timezone: 'Asia/Kolkata',
            request_config: {
                max_pages: parseInt(schedPages.value, 10),
                max_depth: parseInt(schedDepth.value, 10),
                no_robots: schedNoRobots.checked
            }
        };

        const id = schedId.value;
        const url = id ? `/api/schedules/${encodeURIComponent(id)}` : '/api/schedules';
        const method = id ? 'PUT' : 'POST';

        try {
            const res = await fetch(url, {
                method,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            if (res.ok) {
                showToast(id ? 'Schedule updated' : 'Schedule created');
                closeScheduleModal();
                loadSchedules();
            } else {
                const err = await res.json().catch(() => ({}));
                const detail = Array.isArray(err.detail)
                    ? err.detail.map(d => d.msg).join('; ')
                    : err.detail;
                showToast(detail || 'Save failed', 'error');
            }
        } catch (err) {
            showToast('Network error saving schedule', 'error');
        }
    });

    loadSchedules();
});
