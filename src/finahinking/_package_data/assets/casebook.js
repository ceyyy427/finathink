(() => {
  const form = document.getElementById('case-import');
  if (!form) return;
  const label = form.querySelector('[data-case-file-label]');
  const picker = form.querySelector('[data-case-file]');
  const field = form.querySelector('[name="package"]');
  const status = form.querySelector('[data-case-file-status]');
  const restore = form.querySelector('[data-case-restore]');
  let revision = 0;
  label.hidden = false;

  function changed() {
    revision += 1;
    if (restore) restore.disabled = true;
  }
  field.addEventListener('input', () => {
    changed();
    picker.value = '';
    status.textContent = restore ? '内容已更改，请重新复核。' : '';
  });
  picker.addEventListener('change', async () => {
    const file = picker.files[0];
    if (!file) return;
    changed();
    const reading = revision;
    field.value = '';
    status.textContent = '正在读取本机文件。';
    try {
      if (file.size > field.maxLength) throw new Error();
      const contents = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
      if (reading !== revision) return;
      field.value = contents;
      status.textContent = '已载入文件，可以独立复核。';
      form.querySelector('[value="verify"]').focus();
    } catch {
      if (reading !== revision) return;
      status.textContent = '请选择不超过 8 MiB 的 UTF-8 JSON 文件，也可以粘贴完整研究包。';
      field.focus();
    }
  });
})();
