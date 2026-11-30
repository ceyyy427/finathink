// The text remains readable when styles, motion or icons are unavailable.
export function setFeedback(target, state, message) {
  target.dataset.feedback = state;
  target.setAttribute('role', state === 'error' ? 'alert' : 'status');
  target.setAttribute('aria-live', state === 'error' ? 'assertive' : 'polite');
  target.textContent = message;
}
