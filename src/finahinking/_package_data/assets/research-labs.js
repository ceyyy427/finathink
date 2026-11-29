(() => {
  const label = document.querySelector('[data-lab-file-label]');
  const input = label?.querySelector('[data-lab-file]');
  const documentField = document.querySelector('[data-lab-document]');
  if (!label || !input || !documentField) return;
  label.hidden = false;
  input.addEventListener('change', async () => {
    const chosen = input.files[0];
    input.setCustomValidity('');
    if (!chosen) return;
    try {
      if (chosen.size > 1500000) throw new Error();
      const raw = await chosen.text();
      if (input.files[0] !== chosen) return;
      documentField.value = raw;
      documentField.focus();
    } catch {
      input.setCustomValidity('请选择不超过 1.5 MB 的可读 JSON 文件。');
      input.reportValidity();
    }
  });
})();
