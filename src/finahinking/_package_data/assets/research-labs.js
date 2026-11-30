(() => {
  const label = document.querySelector('[data-lab-file-label]');
  const input = label?.querySelector('[data-lab-file]');
  const field = document.querySelector('[data-lab-document]');
  const form = field?.form;
  if (!label || !input || !form) return;
  label.hidden = false;
  const status = form.querySelector('[data-lab-file-status]');
  const undo = form.querySelector('[data-lab-file-undo]');
  const freeze = form.querySelector('button[value="freeze"]');
  const subject = form.dataset.fileSubject || '行情';
  const action = form.dataset.fileAction || '预览';
  const limit = Number(input.dataset.maxBytes) || 1500000;
  const declarations = [...form.querySelectorAll('select[name^="map."], [name="source_declaration"], [name="retrieved_at"], [name="price_currency"], [name="volume_unit"], [name="adjustment"]')];
  let revision = 0;
  let pending = false;
  let previous;

  function note(message) {
    if (status) status.textContent = message;
  }
  function releaseChoice() {
    input.value = '';
    input.setCustomValidity('');
    pending = false;
    ++revision;
    previous = undefined;
    if (undo) undo.hidden = true;
  }
  form.addEventListener('submit', event => {
    if (pending) {
      event.preventDefault();
      note('文件正在读取，读完即可' + action + '。');
    }
  });
  form.addEventListener('input', event => {
    if (event.target === input) return;
    if (freeze) freeze.disabled = true;
    if (previous && declarations.includes(event.target)) previous.frozen = true;
    if (event.target === field) {
      releaseChoice();
      note(subject + '已更改，请重新' + action + '。');
    }
  });
  input.addEventListener('change', async () => {
    const file = input.files[0];
    if (!file) return;
    const current = ++revision;
    previous ??= { text: field.value, frozen: freeze?.disabled };
    input.setCustomValidity('');
    if (freeze) freeze.disabled = true;
    if (undo) undo.hidden = false;
    pending = true;
    note('正在读取本机文件。');
    try {
      if (file.size > limit) throw new Error();
      const text = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(await file.arrayBuffer());
      if (current !== revision) return;
      field.value = input.accept.includes('json') ? text.replace(/^\uFEFF/, '') : text;
      // The replacement file gets its own mapping and provenance at the next server preview.
      for (const control of declarations) control.disabled = true;
      note('已读取 ' + file.name + '，可以' + action + '。');
    } catch {
      if (current !== revision) return;
      const size = limit < 1000000 ? limit / 1000 + ' kB' : limit / 1000000 + ' MB';
      const message = '请选择不超过 ' + size + ' 的 UTF-8 ' + subject + '文件，或粘贴' + subject + '。';
      input.setCustomValidity(message);
      note(message + ' 已保留原输入。');
      if (!status) input.reportValidity();
    } finally {
      if (current === revision) pending = false;
    }
  });
  undo?.addEventListener('click', () => {
    if (!previous) return;
    field.value = previous.text;
    if (freeze) freeze.disabled = previous.frozen;
    for (const control of declarations) control.disabled = false;
    releaseChoice();
    note('已恢复选取文件前的' + subject + '。');
    input.focus();
  });
})();
