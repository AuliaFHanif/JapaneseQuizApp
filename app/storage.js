window.StorageUtils = {
    parse(key, fallback) {
        let raw = null;
        try {
            raw = localStorage.getItem(key);
        } catch (_) {
            return { value: fallback, corrupt: true, raw: null };
        }

        if (raw === null || raw === '') {
            return { value: fallback, corrupt: false, raw };
        }

        try {
            return { value: JSON.parse(raw), corrupt: false, raw };
        } catch (_) {
            console.warn(`Could not read saved localStorage key: ${key}`);
            return { value: fallback, corrupt: true, raw };
        }
    },

    escapeHtml(value) {
        if (value == null) return '';
        return String(value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }
};
