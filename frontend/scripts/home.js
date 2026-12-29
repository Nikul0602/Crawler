// Public Home Page theme initialization & toggle (external file to stay CSP-clean).
(function () {
    const saved = localStorage.getItem('crawlmaster-theme') || 'light';
    document.documentElement.dataset.theme = saved;

    function updateLabel(btn) {
        const isDark = document.documentElement.dataset.theme === 'dark';
        const next = isDark ? 'light' : 'dark';
        btn.setAttribute('aria-label', `Switch to ${next} theme`);
        btn.setAttribute('title', `Switch to ${next} theme`);
    }

    document.addEventListener('DOMContentLoaded', () => {
        const toggle = document.getElementById('theme-toggle');
        if (!toggle) return;
        updateLabel(toggle);
        toggle.addEventListener('click', () => {
            const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
            document.documentElement.dataset.theme = next;
            localStorage.setItem('crawlmaster-theme', next);
            updateLabel(toggle);
        });
    });
})();
