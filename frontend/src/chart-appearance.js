// Canvas renderers read the same tokens as the surrounding document.
export function chartAppearance(element) {
  const win = element.ownerDocument.defaultView;
  const style = win.getComputedStyle(element);
  const token = (name, fallback) => style.getPropertyValue(name).trim() || fallback;
  const duration = (name, fallback) => {
    const value = token(name, fallback);
    return Number.parseFloat(value) * (value.endsWith('ms') ? 1 : 1000);
  };
  return {
    motion: !win.matchMedia('(prefers-reduced-motion: reduce)').matches,
    arrive: duration('--motion-arrive', '150ms'), feedback: duration('--motion-feedback', '110ms'),
    ink: token('--text-primary', '#202923'), axis: token('--text-secondary', '#535f55'),
    line: token('--border', '#d5d6ca'), surface: token('--surface', '#fbf9f3'), accent: token('--evidence', '#154f44'),
    up: token('--success', '#346041'), down: token('--error', '#993d27'),
  };
}

export function chartTiming(palette) {
  return { animation: palette.motion, animationDuration: palette.arrive, animationDurationUpdate: palette.feedback,
    animationEasing: 'cubicOut', animationEasingUpdate: 'cubicOut' };
}

export function followDisplayPreferences(element, refresh) {
  const win = element.ownerDocument.defaultView;
  const media = ['(prefers-color-scheme: dark)', '(prefers-reduced-motion: reduce)'].map(query => win.matchMedia(query));
  for (const query of media) query.addEventListener('change', refresh);
  return () => { for (const query of media) query.removeEventListener('change', refresh); };
}
