'use strict';
const root = document.querySelector('#knowledge');
const status = document.querySelector('#knowledge-status');
let busy = false;
const hasUnsavedMetadata = () => [...root.querySelectorAll('[data-topic], [data-excerpt]')].some(field => field.value !== field.defaultValue);
async function change(operation, payload, expected = root.dataset.revision) {
    if (busy) return;
    if (['upload', 'remove'].includes(operation) && hasUnsavedMetadata()) {
        status.textContent = 'Publish or reload to discard unsaved metadata edits before changing documents.';
        return;
    }
    busy = true;
    const controls = [...root.querySelectorAll('button')];
    controls.forEach(button => button.disabled = true);
    status.textContent = operation === 'publish' ? 'Validating and indexing the reviewed release. The current release remains available.' : operation === 'upload' ? 'Extracting and checking the document locally. Scanned pages may take longer.' : 'Saving changes…';
    try {
        const response = await fetch(`/ops/knowledge/${operation}`, {
            method: 'POST', credentials: 'same-origin',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({expected, ...payload})
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : `Request failed (${response.status}). Reload to check the active release.`);
        if (result.ok !== true) throw new Error('Unexpected response. Reload to check the active release.');
        if (operation === 'messages') {
            root.dataset.active = result.revision;
            root.querySelectorAll('[data-phrases], [data-reply]').forEach(field => field.defaultValue = field.value);
            status.textContent = 'Service messages saved. Document drafts and indexes are unchanged.';
            controls.forEach(button => button.disabled = false);
            busy = false;
        } else if (operation === 'publish' || operation === 'discard' || operation === 'rollback') window.location.assign('/ops/knowledge');
        else window.location.reload();
    } catch (error) {
        status.textContent = String(error.message || 'Request failed. Refresh to check the release status.');
        controls.forEach(button => button.disabled = false);
        busy = false;
    }
}
document.querySelector('#upload-form')?.addEventListener('submit', async event => {
    event.preventDefault();
    const file = document.querySelector('#pdf').files[0];
    if (!file || file.size > 10000000) { status.textContent = 'Choose a supported document no larger than 10 MB.'; return; }
    const reader = new FileReader();
    reader.onload = () => change('upload', {name: file.name, data: String(reader.result).split(',')[1]});
    reader.onerror = () => { status.textContent = 'Unable to read the selected file.'; };
    reader.readAsDataURL(file);
});
root.querySelectorAll('[data-remove]').forEach(button => button.addEventListener('click', () => change('remove', {name: button.dataset.remove})));
root.querySelectorAll('[data-rollback]').forEach(button => button.addEventListener('click', () => change('rollback', {revision: button.dataset.rollback}, root.dataset.active)));
document.querySelector('#edit-messages')?.addEventListener('click', event => {
    if (hasUnsavedMetadata() && !window.confirm('Leave without saving these document metadata edits?')) event.preventDefault();
});
document.querySelector('#edit')?.addEventListener('click', () => change('edit', {}));
document.querySelector('#discard')?.addEventListener('click', () => change('discard', {}));
document.querySelector('#publish')?.addEventListener('click', () => {
    if (!document.querySelector('#public-approval').checked) { status.textContent = 'Review the draft and confirm public-content approval.'; return; }
    const collect = (selector, key) => Object.fromEntries([...root.querySelectorAll(selector)].filter(field => field.value.trim()).map(field => [field.dataset[key], field.value.trim()]));
    change('publish', {approved: true, topics: collect('[data-topic]', 'topic'), excerpts: collect('[data-excerpt]', 'excerpt')});
});
document.querySelector('#messages-form')?.addEventListener('submit', event => {
    event.preventDefault();
    const conversation = [...root.querySelectorAll('[data-message]')].map(group => ({
        id: group.dataset.message,
        phrases: group.querySelector('[data-phrases]').value.split(/\r?\n/).map(text => text.trim()).filter(Boolean),
        reply: group.querySelector('[data-reply]').value.trim()
    }));
    change('messages', {conversation}, root.dataset.active);
});
