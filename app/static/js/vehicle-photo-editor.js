/* Vehicle photos use locally served Cropper.js 1.6.2 (MIT). */
document.addEventListener('DOMContentLoaded', () => {
    const dialog = document.getElementById('vehicle-photo-editor');
    if (!dialog || typeof Cropper === 'undefined') return;
    const image = dialog.querySelector('#photo-editor-image');
    const stage = dialog.querySelector('.photo-editor-stage');
    const slider = dialog.querySelector('#photo-editor-zoom');
    const output = dialog.querySelector('#photo-editor-zoom-value');
    const save = dialog.querySelector('[data-photo-save]');
    const error = dialog.querySelector('[data-photo-error]');
    const fileInput = document.querySelector('[data-vehicle-photo-input]');
    const preview = document.querySelector('[data-vehicle-photo-preview]');
    const editButton = document.querySelector('[data-photo-edit-current]');
    const formMode = dialog.dataset.mode === 'form';
    let cropper, objectURL, previewURL, originalFile, acceptedFile, pendingFile;
    let baseZoom = 0, saving = false, applied = false, trigger;

    const showError = message => { error.textContent = message; error.hidden = false; };
    function updateZoom(ratio) {
        if (!baseZoom) return;
        const percent = Math.round(ratio / baseZoom * 100);
        slider.value = Math.max(100, Math.min(500, percent));
        output.value = `${percent}%`;
    }
    function setBaseline() {
        const data = cropper.getImageData();
        baseZoom = data.width / data.naturalWidth;
        slider.value = '100'; output.value = '100%';
    }
    function close() {
        if (saving) return;
        cleanupEditor(); dialog.close(); trigger?.focus();
    }
    function open(source, file) {
        trigger = document.activeElement;
        pendingFile = file || null;
        applied = false; saving = false; baseZoom = 0;
        error.hidden = true; save.disabled = true;
        dialog.showModal(); document.body.style.overflow = 'hidden';
        if (file) {
            objectURL = URL.createObjectURL(file);
            source = objectURL;
        }
        if (!source && !file) { image.removeAttribute('src'); return; }
        image.onload = () => {
            cropper = new Cropper(image, {
                aspectRatio: 1, viewMode: 1, dragMode: 'move', autoCropArea: 1,
                cropBoxMovable: false, cropBoxResizable: false,
                toggleDragModeOnDblclick: false, checkOrientation: true,
                ready() { if (dialog.open && cropper) { setBaseline(); save.disabled = false; } },
                zoom(event) {
                    if (baseZoom && event.detail.ratio > baseZoom * 5) { event.preventDefault(); return; }
                    updateZoom(event.detail.ratio);
                },
            });
        };
        image.onerror = () => showError(dialog.dataset.invalid);
        image.src = source;
    }
    fileInput?.addEventListener('change', () => {
        const file = fileInput.files[0];
        if (!file) return;
        if (!['image/jpeg', 'image/png', 'image/gif', 'image/webp'].includes(file.type) || file.size > 10 * 1024 * 1024) {
            const previous = new DataTransfer();
            if (acceptedFile) previous.items.add(acceptedFile);
            fileInput.files = previous.files;
            open(null, null);
            showError(dialog.dataset.invalid);
            return;
        }
        open(null, file);
    });
    document.querySelectorAll('[data-photo-source]').forEach(button => {
        button.addEventListener('click', event => { event.preventDefault(); open(button.dataset.photoSource); });
    });
    editButton?.addEventListener('click', () => open(editButton.dataset.photoEditCurrent, originalFile));
    document.querySelector('[data-photo-choose]')?.addEventListener('click', () => fileInput.click());
    dialog.querySelectorAll('[data-photo-cancel]').forEach(button => button.addEventListener('click', close));
    dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
    dialog.addEventListener('click', event => { if (event.target === dialog) close(); });
    function cleanupEditor() {
        cropper?.destroy(); cropper = null; image.onload = null; image.onerror = null; image.removeAttribute('src');
        if (objectURL) URL.revokeObjectURL(objectURL);
        objectURL = null;
        document.body.style.overflow = '';
        if (!applied && fileInput) {
            const previous = new DataTransfer();
            if (acceptedFile) previous.items.add(acceptedFile);
            fileInput.files = previous.files;
        }
    }
    dialog.addEventListener('close', () => { if (!dialog.open) cleanupEditor(); });
    slider.addEventListener('input', () => { if (cropper) cropper.zoomTo(baseZoom * Number(slider.value) / 100); });
    dialog.querySelectorAll('[data-photo-zoom]').forEach(button => button.addEventListener('click', () => cropper?.zoom(Number(button.dataset.photoZoom))));
    dialog.querySelector('[data-photo-reset]').addEventListener('click', () => { if (cropper) { baseZoom = 0; cropper.reset(); setBaseline(); } });
    dialog.querySelector('[data-photo-rotate]').addEventListener('click', () => {
        if (!cropper) return;
        baseZoom = 0; cropper.rotate(90); cropper.zoomTo(0.0001); setBaseline();
    });
    stage.addEventListener('keydown', event => {
        if (!cropper) return;
        const moves = {ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, -10], ArrowDown: [0, 10]};
        if (moves[event.key]) { event.preventDefault(); cropper.move(...moves[event.key]); }
    });
    save.addEventListener('click', async () => {
        if (!cropper || saving) return;
        saving = true; error.hidden = true; dialog.setAttribute('aria-busy', 'true');
        dialog.querySelectorAll('button, input').forEach(control => control.disabled = true);
        try {
            const canvas = cropper.getCroppedCanvas({width: 1024, height: 1024, fillColor: '#fff', imageSmoothingQuality: 'high'});
            const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.92));
            if (!blob) { showError(dialog.dataset.invalid); return; }
            const file = new File([blob], 'vehicle-photo.jpg', {type: 'image/jpeg'});
            if (formMode) {
                const transfer = new DataTransfer(); transfer.items.add(file); fileInput.files = transfer.files;
                acceptedFile = file; originalFile = pendingFile || originalFile;
                if (previewURL) URL.revokeObjectURL(previewURL);
                previewURL = URL.createObjectURL(blob); preview.src = previewURL; preview.hidden = false;
                if (editButton) editButton.hidden = false;
                document.querySelector('[data-photo-pending]').hidden = false;
                applied = true; saving = false; close();
            } else {
                const data = new FormData(); data.append('image', file);
                const csrf = document.querySelector('meta[name="csrf-token"]').content;
                const response = await fetch(dialog.dataset.endpoint, {method: 'POST', headers: {'X-CSRFToken': csrf, 'Accept': 'application/json'}, body: data, redirect: 'error'});
                if (!response.ok) {
                    const body = await response.json().catch(() => ({}));
                    showError(body.error || dialog.dataset.saveError); return;
                }
                const result = await response.json();
                if (!result.image_url) { showError(dialog.dataset.saveError); return; }
                applied = true; window.location.reload();
            }
        } catch { showError(dialog.dataset.saveError); }
        finally {
            saving = false; dialog.removeAttribute('aria-busy');
            dialog.querySelectorAll('button, input').forEach(control => control.disabled = false);
        }
    });
});
