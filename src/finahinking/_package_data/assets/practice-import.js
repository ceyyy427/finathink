(() => {
  const form = document.querySelector('[data-practice-library-files]');
  if (!form || !window.FileReader) return;
  const picker = form.querySelector('input[type="file"]');
  const fields = [...form.querySelectorAll('[data-encoded-table]')];
  const submit = form.querySelector('button[type="submit"]');
  const status = form.querySelector('[role="status"]');
  const undo = form.querySelector('[data-practice-file-undo]');
  let revision = 0;
  const read = file => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = reject;
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.readAsDataURL(file);
  });
  function clear() {
    ++revision;
    fields.forEach(field => { field.value = ''; });
    submit.disabled = true;
  }
  picker.addEventListener('change', async () => {
    clear();
    const files = Array.from(picker.files || []);
    const current = revision;
    undo.hidden = !files.length;
    if (files.length !== 2 || files.some(file => file.size === 0 || file.size > 650000)) {
      status.textContent = '请同时选取两份月度文件，每份最多 650 KB。';
      return;
    }
    status.textContent = '正在读取两份本机文件。';
    try {
      const results = await Promise.all(files.map(read));
      if (current !== revision) return;
      fields.forEach((field, index) => { field.value = results[index]; });
      submit.disabled = false;
      status.textContent = '已载入 ' + files.map(file => file.name).join('、') + '。';
    } catch {
      if (current === revision) status.textContent = '文件读取失败，请重新选择，或粘贴 CSV 正文。';
    }
  });
  undo.addEventListener('click', () => {
    clear();
    picker.value = '';
    undo.hidden = true;
    status.textContent = '已撤回文件选择。';
    picker.focus();
  });
  form.hidden = false;
})();
