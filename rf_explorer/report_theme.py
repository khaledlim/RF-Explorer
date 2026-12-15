THEME_BUTTON = """<button class="theme-toggle" type="button" title="Switch to dark mode"
 aria-label="Switch to dark mode">
 <svg class="theme-moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.9 13.3A9 9 0 0 1 10.7 3.1 9 9 0 1 0 20.9 13.3Z"/></svg>
 <svg class="theme-sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
</button>"""

THEME_STYLE = """<style>
.lang-selector{display:flex;align-items:center;gap:6px}
.theme-toggle{display:inline-grid;place-items:center;flex:none;width:40px;height:40px;
 border:1px solid #d5dfe8;border-radius:8px;background:#f5f7fa;color:#243a50;cursor:pointer}
.theme-toggle:hover{border-color:#087d8b}
.theme-toggle:focus-visible{outline:2px solid #087d8b;outline-offset:2px}
.theme-toggle svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.theme-toggle .theme-sun,[data-theme="dark"] .theme-toggle .theme-moon{display:none}
[data-theme="dark"] .theme-toggle .theme-sun{display:block}
@media screen{html[data-theme="dark"]{background:#f5f7fa;filter:invert(.93) hue-rotate(180deg)}}
@media print{.theme-toggle{display:none}}
</style>"""

THEME_SCRIPT = """<script>
(() => {
    const root = document.documentElement;
    const button = document.querySelector('.theme-toggle');
    function setTheme(theme) {
        root.dataset.theme = theme;
        const label = theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
        button.title = label;
        button.setAttribute('aria-label', label);
    }
    button.addEventListener('click', () => setTheme(root.dataset.theme === 'dark' ? 'light' : 'dark'));
    if (window.parent !== window) {
        window.addEventListener('message', event => {
            if (event.source !== window.parent || event.data?.type !== 'rf-report-theme') return;
            const theme = event.data.theme;
            if (theme === 'light' || theme === 'dark') setTheme(theme);
        });
        window.parent.postMessage({type:'rf-report-theme-ready'}, '*');
    }
})();
</script>"""
