(() => {
  const form = document.getElementById('case-import');
  if (!form) return;
  const label = form.querySelector('[data-case-file-label]');
  const picker = form.querySelector('[data-case-file]');
  const field = form.querySelector('[name="package"]');
  const status = form.querySelector('[data-case-file-status]');
  const restore = form.querySelector('[data-case-restore]');
  const manual = form.querySelector('[data-case-manual]');
  const undo = form.querySelector('[data-case-file-undo]');
  let revision = 0;
  let loading = false;
  let previous;
  label.hidden = false;
  manual.open = false;
  field.addEventListener('invalid', () => { manual.open = true; });
  form.addEventListener('submit', event => {
    if (!loading) return;
    event.preventDefault();
    status.textContent = '文件正在读取，读完即可复核。';
  });
  function releaseChoice() {
    ++revision;
    loading = false;
    previous = undefined;
    undo.hidden = true;
    picker.value = '';
    picker.setCustomValidity('');
  }
  field.addEventListener('input', () => {
    releaseChoice();
    if (restore) restore.disabled = true;
    status.textContent = restore ? '内容已更改，请重新复核。' : '';
  });
  picker.addEventListener('change', async () => {
    const file = picker.files[0];
    if (!file) return;
    const reading = ++revision;
    previous ??= { text: field.value, disabled: restore?.disabled, open: manual.open };
    if (restore) restore.disabled = true;
    picker.setCustomValidity('');
    undo.hidden = false;
    loading = true;
    status.textContent = '正在读取本机文件。';
    try {
      if (file.size > field.maxLength) throw new Error();
      const contents = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
      if (reading !== revision) return;
      field.value = contents;
      status.textContent = '已载入文件，可以独立复核。';
    } catch {
      if (reading !== revision) return;
      const message = '请选择不超过 8 MiB 的 UTF-8 JSON 文件，也可以粘贴完整研究包。';
      picker.setCustomValidity(message);
      status.textContent = message + ' 已保留原内容。';
    } finally {
      if (reading === revision) loading = false;
    }
  });
  undo.addEventListener('click', () => {
    if (!previous) return;
    field.value = previous.text;
    manual.open = previous.open;
    if (restore) restore.disabled = previous.disabled;
    releaseChoice();
    status.textContent = '已恢复之前的研究包。';
    picker.focus();
  });
})();
