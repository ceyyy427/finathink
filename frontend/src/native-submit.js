/** Keep the browser's validation, successful controls and native history. */
export function mountNativeResearchForms(doc) {
  const view = doc.defaultView;
  const forms = [...doc.querySelectorAll('form[data-research-submit][method="post" i]')];
  if (!forms.length) return;
  const pending = new Map();
  const messages = new Map();
  for (const form of forms) {
    const note = doc.createElement('span');
    note.className = 'native-submit-status';
    note.setAttribute('role', 'status');
    note.setAttribute('aria-live', 'polite');
    form.append(note);
    messages.set(form, note);
  }
  function reset(message = '') {
    for (const [form, { button, previousBusy }] of pending) {
      delete form.dataset.submitting;
      if (button) {
        delete button.dataset.submitMessage;
        if (previousBusy == null) button.removeAttribute('aria-busy');
        else button.setAttribute('aria-busy', previousBusy);
        button.style.removeProperty('--pending-ink');
      }
      const note = messages.get(form);
      note.classList.toggle('native-submit-visible', Boolean(message));
      note.textContent = message;
    }
    pending.clear();
  }
  function submit(event) {
    const form = event.target;
    const note = messages.get(form);
    if (!note || event.defaultPrevented) return;
    if (pending.has(form)) { event.preventDefault(); return; }
    const button = event.submitter;
    pending.set(form, { button, previousBusy: button?.getAttribute('aria-busy') });
    form.dataset.submitting = 'true';
    const copy = '正在核对…';
    if (button) {
      button.style.setProperty('--pending-ink', view.getComputedStyle(button).color);
      button.dataset.submitMessage = copy;
      button.setAttribute('aria-busy', 'true');
    }
    note.classList.toggle('native-submit-visible', button?.tagName !== 'BUTTON');
    note.textContent = copy;
  }
  function stop(event) {
    if (event.key !== 'Escape' || event.isComposing || event.defaultPrevented || !pending.size) return;
    event.preventDefault();
    reset('已停止等待。');
    view.stop();
  }
  const restored = () => reset();
  doc.addEventListener('submit', submit);
  doc.addEventListener('keydown', stop);
  view.addEventListener('pageshow', restored);
  view.navigation?.addEventListener('navigateerror', restored);
  return () => {
    doc.removeEventListener('submit', submit);
    doc.removeEventListener('keydown', stop);
    view.removeEventListener('pageshow', restored);
    view.navigation?.removeEventListener('navigateerror', restored);
    reset();
    messages.forEach(note => note.remove());
  };
}
