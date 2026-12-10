// Keep the viewport for a single list -> edit -> list round trip (#452).
// Filters stay in the URL, so visiting Fuel Logs afresh starts unfiltered.
document.addEventListener('DOMContentLoaded', () => {
    const key = 'may:fuel-list-return';
    const list = document.querySelector('script[data-fuel-list-url]').dataset.fuelListUrl;
    const tables = document.querySelectorAll('[data-fuel-list-scroll]');
    try {
        const saved = JSON.parse(sessionStorage.getItem(key) || 'null');
        sessionStorage.removeItem(key);
        const returning = /^#(?:fuel-log|charging-session)-\d+$/.test(location.hash);
        if (returning && saved && saved.url === list && Date.now() - saved.at < 30 * 60 * 1000) {
            window.addEventListener('load', () => {
                tables.forEach(table => {
                    const left = saved.tables && saved.tables[table.dataset.fuelListScroll];
                    if (Number.isFinite(left)) table.scrollLeft = left;
                });
                window.scrollTo(saved.x, saved.y);
            }, {once: true});
        }
    } catch (_) { /* Row anchors still work when storage is disabled. */ }

    function remember() {
        try {
            sessionStorage.setItem(key, JSON.stringify({
                url: list, x: window.scrollX, y: window.scrollY, at: Date.now(),
                tables: Object.fromEntries(Array.from(tables, table =>
                    [table.dataset.fuelListScroll, table.scrollLeft]))
            }));
        } catch (_) { /* Storage is optional. */ }
    }
    document.addEventListener('click', event => {
        const link = event.target.closest('a');
        if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey &&
            event.button === 0 && link.href.includes('/edit?next=')) remember();
    });
    document.addEventListener('submit', event => {
        if (!event.defaultPrevented && event.target.querySelector('input[name="next"]')) remember();
    });
});
