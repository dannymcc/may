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
    let frame, selection, baseZoom = 0, fitZoom = 0;
    let saving = false, applied = false, trigger;

    const showError = message => { error.textContent = message; error.hidden = false; };
    function fitPhoto(action) {
        if (!cropper) return;
        // Ignore intermediate crop events until the new frame is in place.
        baseZoom = 0;
        if (action === 'reset') cropper.reset();
        if (action === 'rotate') cropper.rotate(90);

        // Keep 100% as the point where the image fills the square. The
        // lower limit fits the long side, including after a quarter turn.
        frame = cropper.getContainerData();
        const {width, height} = frame;
        const {naturalWidth, naturalHeight} = cropper.getCanvasData();
        const size = Math.min(width, height);
        cropper.setCropBoxData({width: size, left: (width - size) / 2, top: (height - size) / 2});
        baseZoom = size / Math.min(naturalWidth, naturalHeight);
        fitZoom = size / Math.max(naturalWidth, naturalHeight);
        slider.min = Math.max(1, Math.round(fitZoom / baseZoom * 100));
        // A resize rebuilds Cropper's canvas. Restore the selected source
        // rectangle instead of centring the image again.
        if (action === 'resize' && selection) {
            const scale = size / selection.width;
            cropper.setCanvasData({
                width: naturalWidth * scale,
                left: (width - size) / 2 - selection.x * scale,
                top: (height - size) / 2 - selection.y * scale,
            });
            return;
        }
        cropper.setCanvasData({
            width: naturalWidth * fitZoom,
            left: (width - naturalWidth * fitZoom) / 2,
            top: (height - naturalHeight * fitZoom) / 2,
        });
    }
    function syncCrop() {
        if (!baseZoom) return;
        // Cropper rebuilds the canvas when the stage changes size.
        const {width, height} = cropper.getContainerData();
        if (width !== frame.width || height !== frame.height) {
            fitPhoto('resize');
            return;
        }
        const box = cropper.getCropBoxData();
        const canvas = cropper.getCanvasData();
        // Keep each side inside the square if it fits, or covering it if larger.
        function constrain(position, start, spare) {
            return Math.max(start + Math.min(0, spare), Math.min(position, start + Math.max(0, spare)));
        }
        const left = constrain(canvas.left, box.left, box.width - canvas.width);
        const top = constrain(canvas.top, box.top, box.height - canvas.height);
        if (left !== canvas.left || top !== canvas.top) {
            cropper.moveTo(left, top);
            return;
        }
        selection = cropper.getData();
        const percent = Math.round(canvas.width / canvas.naturalWidth / baseZoom * 100);
        slider.value = percent;
        output.value = `${slider.value}%`;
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
                aspectRatio: 1, viewMode: 0, restore: false, dragMode: 'move', autoCropArea: 1,
                cropBoxMovable: false, cropBoxResizable: false,
                toggleDragModeOnDblclick: false, checkOrientation: true,
                ready() { if (dialog.open && cropper) { fitPhoto(); save.disabled = false; } },
                crop: syncCrop,
                zoom(event) {
                    if (!baseZoom) return;
                    const ratio = event.detail.ratio;
                    const bounded = Math.max(fitZoom, Math.min(baseZoom * 5, ratio));
                    if (bounded !== ratio) {
                        event.preventDefault();
                        cropper.zoomTo(bounded);
                    }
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
        baseZoom = 0;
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
    slider.addEventListener('input', () => {
        if (baseZoom) cropper.zoomTo(slider.value === slider.min ? fitZoom : baseZoom * Number(slider.value) / 100);
    });
    dialog.querySelectorAll('[data-photo-zoom]').forEach(button => button.addEventListener('click', () => cropper?.zoom(Number(button.dataset.photoZoom))));
    dialog.querySelector('[data-photo-reset]').addEventListener('click', () => { if (baseZoom) fitPhoto('reset'); });
    dialog.querySelector('[data-photo-rotate]').addEventListener('click', () => { if (baseZoom) fitPhoto('rotate'); });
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
