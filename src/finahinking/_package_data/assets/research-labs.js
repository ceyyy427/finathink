(() => {
  const label = document.querySelector('[data-lab-file-label]');
  const input = label?.querySelector('[data-lab-file]');
  const documentField = document.querySelector('[data-lab-document]');
  const form = documentField?.form;
  if (!label || !input || !form) return;
  label.hidden = false;
  let loading = false;
  form.addEventListener('submit', event => {
    if (loading) event.preventDefault();
  });
  documentField.addEventListener('input', () => {
    input.value = '';
    loading = false;
    input.setCustomValidity('');
  });
  input.addEventListener('change', async () => {
    const file = input.files[0];
    input.setCustomValidity('');
    if (!file) {
      loading = false;
      return;
    }
    loading = true;
    documentField.value = '';
    const previous = form.elements.namedItem('preview_ref');
    if (previous) previous.value = '';
    const freeze = form.querySelector('button[value="freeze"]');
    if (freeze) freeze.disabled = true;
    try {
      if (file.size > 1500000) throw new Error();
      const data = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(await file.arrayBuffer());
      if (input.files[0] !== file) return;
      documentField.value = input.accept.includes('json') ? data.replace(/^\uFEFF/, '') : data;
      documentField.focus();
    } catch {
      if (input.files[0] !== file) return;
      input.setCustomValidity('请选择不超过 1.5 MB 的 UTF-8 行情文件。');
      input.reportValidity();
    } finally {
      if (input.files[0] === file) loading = false;
    }
  });
})();
