// The native forms also accept pasted CSV or JSON. Reading a file is optional.
(() => {
  for (const group of document.querySelectorAll('[data-ret-upload]')) {
    const label = group.querySelector('[data-ret-picker]');
    const picker = label.querySelector('input');
    const target = group.querySelector('[data-ret-target]');
    const text = group.querySelector('[data-ret-text]');
    const undo = group.querySelector('[data-ret-undo]');
    const status = group.querySelector('[role="status"]');
    const base64 = picker.dataset.encoding === 'base64';
    let revision = 0;
    let pending = false;
    let before = base64 && target.value ? text.value : undefined;
    undo.hidden = before === undefined;
    label.hidden = false;

    function release() {
      revision += 1;
      pending = false;
      before = undefined;
      picker.value = '';
      picker.setCustomValidity('');
      undo.hidden = true;
    }
    picker.form.addEventListener('submit', event => {
      if (pending || !picker.checkValidity()) {
        event.preventDefault();
        status.textContent = pending ? '文件正在读取，请稍候。' : picker.validationMessage;
      }
    }, true);
    text.addEventListener('input', () => {
      if (base64) target.value = '';
      release();
      status.textContent = '';
    });
    undo.addEventListener('click', () => {
      if (before !== undefined) text.value = before;
      if (base64) target.value = '';
      release();
      status.textContent = '已恢复选取文件前的正文。';
      picker.focus();
    });
    picker.addEventListener('change', async () => {
      const file = picker.files[0];
      if (!file) return;
      const current = ++revision;
      before ??= text.value;
      pending = true;
      undo.hidden = false;
      picker.setCustomValidity('');
      status.textContent = '正在读取本机文件。';
      try {
        if (!file.size || file.size > Number(picker.dataset.limit)) {
          throw new Error('请选择非空文件，最大为 ' + Number(picker.dataset.limit) / 1000 + ' KB。');
        }
        let value;
        if (base64) {
          value = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(',')[1]);
            reader.onerror = () => reject(new Error('无法读取文件，请重新选择。'));
            reader.readAsDataURL(file);
          });
        } else {
          value = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
        }
        if (current !== revision) return;
        if (base64) text.value = '';
        target.value = value;
        status.textContent = '已载入 ' + file.name + '。';
      } catch (error) {
        if (current !== revision) return;
        const message = error instanceof TypeError ? '请选用 UTF-8 编码的文件。' : error.message;
        picker.setCustomValidity(message);
        status.textContent = message;
      } finally {
        if (current === revision) pending = false;
      }
    });
  }
})();
