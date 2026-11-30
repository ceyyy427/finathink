import { mountNativeResearchForms } from './native-submit.js';

/** Local navigation only. No fetch, model call, or research submission. */
export function searchNavigation(entries, query) {
  const needle = String(query ?? '').slice(0, 80).trim().normalize('NFKC').toLowerCase();
  const seen = new Set();
  return entries.filter((entry) => {
    if (!entry || !/^\/(?!\/)[a-z0-9/_-]*$/i.test(entry.href) || typeof entry.label !== 'string' || !entry.label.trim()) return false;
    if (seen.has(entry.href) || !entry.label.normalize('NFKC').toLowerCase().includes(needle)) return false;
    seen.add(entry.href);
    return true;
  }).slice(0, 12).map(({ href, label }) => ({ href, label }));
}

export function mountAppShell(doc) {
  const root = doc.querySelector('[data-finathink-shell]');
  if (!root || root._finathinkShellCleanup) return root?._finathinkShellCleanup;
  const view = doc.defaultView;
  const nav = root.querySelector('#shell-navigation');
  const frame = root.querySelector('[data-shell-frame]');
  const menu = root.querySelector('[data-shell-menu]');
  const close = root.querySelector('[data-shell-close]');
  const shade = root.querySelector('[data-shell-shade]');
  const search = doc.querySelector('#shell-search');
  const searchOpen = root.querySelector('[data-shell-search-open]');
  const searchClose = search?.querySelector('[data-shell-search-close]');
  const input = search?.querySelector('[data-shell-search-input]');
  const results = search?.querySelector('[data-shell-search-results]');
  const status = search?.querySelector('[data-shell-search-status]');
  if (!view || !nav || !frame || !menu || !close || !shade || !search || !input || !results) return;
  const viewport = view.matchMedia('(max-width: 800px)');
  const entries = [...root.querySelectorAll('.atlas-tabs a, #shell-navigation a.nav-link')].map((link) => ({ href: link.getAttribute('href'), label: link.textContent.trim() }));
  let opened = false;
  let searchPrevious = null;
  let backdropPress = false;

  const updateNavigation = () => {
    nav.inert = !opened;
    if (nav.inert) nav.setAttribute('aria-hidden', 'true');
    else nav.removeAttribute('aria-hidden');
    frame.inert = opened;
    menu.setAttribute('aria-expanded', String(opened));
    root.dataset.navigationOpen = String(opened);
    shade.inert = !opened;
    doc.body.style.overflow = opened ? 'hidden' : '';
  };
  const closeNavigation = (restore = true) => {
    const wasOpen = opened;
    opened = false;
    updateNavigation();
    if (wasOpen && restore) menu.focus({ preventScroll: true });
  };
  const openNavigation = () => {
    root.dataset.navigationInteracted = 'true';
    opened = true;
    updateNavigation();
    close.focus({ preventScroll: true });
  };
  const resize = () => closeNavigation();
  const onNavClick = (event) => {
    if (event.target.closest('a[href]')) closeNavigation(false);
  };
  const updateResults = () => {
    const matches = searchNavigation(entries, input.value);
    results.replaceChildren(...matches.map((item) => {
      const link = doc.createElement('a');
      link.className = 'shell-search-result';
      link.href = item.href;
      const name = doc.createElement('span');
      name.textContent = item.label;
      link.append(name);
      return link;
    }));
    if (status) status.textContent = matches.length ? `找到 ${matches.length} 个功能入口` : '没有匹配的入口，请换一个关键词。';
  };
  const openSearch = (event) => {
    if (search.open) return;
    searchPrevious = doc.activeElement;
    if (opened) searchPrevious = menu;
    else if (event?.currentTarget === searchOpen || searchPrevious === doc.body) searchPrevious = searchOpen;
    closeNavigation(false);
    updateResults();
    search.inert = false;
    search.removeAttribute('aria-hidden');
    search.showModal();
    input.focus({ preventScroll: true });
    input.select();
  };
  const restoreSearchFocus = () => {
    if (search.open || !searchPrevious) return;
    search.inert = true;
    search.setAttribute('aria-hidden', 'true');
    const target = searchPrevious?.isConnected && !searchPrevious.closest('[inert]') ? searchPrevious : searchOpen;
    searchPrevious = null;
    target?.focus({ preventScroll: true });
  };
  const closeSearch = () => {
    if (!search.open) return;
    search.close();
    restoreSearchFocus();
  };
  const outsideDialog = (event) => {
    if (event.target !== search) return false;
    const bounds = search.getBoundingClientRect();
    return event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom;
  };
  const beginBackdrop = (event) => { backdropPress = outsideDialog(event); };
  const endBackdrop = (event) => {
    if (backdropPress && outsideDialog(event)) closeSearch();
    backdropPress = false;
  };
  const navigateResults = (event) => {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const links = [...results.querySelectorAll('a')];
    const index = links.indexOf(doc.activeElement);
    if (!links.length || (index < 0 && doc.activeElement !== input)) return;
    if (event.key === 'Enter' && doc.activeElement === input) {
      event.preventDefault();
      links[0].click();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      let next;
      if (event.key === 'ArrowDown') next = links[(index + 1) % links.length];
      else if (index === 0) next = input;
      else next = links[index < 0 ? links.length - 1 : index - 1];
      next.focus();
    }
  };
  const onKey = (event) => {
    if (event.isComposing || event.defaultPrevented) return;
    if (event.key === 'Escape' && search.open) {
      event.preventDefault();
      closeSearch();
      return;
    }
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      if (search.open) closeSearch();
      else openSearch();
      return;
    }
    if (event.key === 'Escape' && opened) {
      event.preventDefault();
      closeNavigation();
    }
    if (event.key === 'Tab' && opened) {
      const items = [...nav.querySelectorAll('a[href], button:not(:disabled), summary')].filter((item) => item.getClientRects().length && !item.hidden);
      const first = items[0];
      const last = items.at(-1);
      if (event.shiftKey && doc.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && doc.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  };
  root.dataset.shellEnhanced = 'true';
  menu.hidden = false;
  close.hidden = false;
  searchOpen.hidden = false;
  shade.hidden = false;
  search.inert = !search.open;
  updateNavigation();
  menu.addEventListener('click', openNavigation);
  close.addEventListener('click', closeNavigation);
  shade.addEventListener('click', closeNavigation);
  nav.addEventListener('click', onNavClick);
  viewport.addEventListener('change', resize);
  searchOpen.addEventListener('click', openSearch);
  searchClose?.addEventListener('click', closeSearch);
  search.addEventListener('close', restoreSearchFocus);
  search.addEventListener('keydown', navigateResults);
  search.addEventListener('pointerdown', beginBackdrop);
  search.addEventListener('click', endBackdrop);
  input.addEventListener('input', updateResults);
  doc.addEventListener('keydown', onKey);
  const releaseForms = mountNativeResearchForms(doc);
  const cleanup = () => {
    releaseForms?.();
    closeNavigation(false);
    nav.inert = false;
    nav.removeAttribute('aria-hidden');
    menu.removeEventListener('click', openNavigation);
    close.removeEventListener('click', closeNavigation);
    shade.removeEventListener('click', closeNavigation);
    nav.removeEventListener('click', onNavClick);
    viewport.removeEventListener('change', resize);
    searchOpen.removeEventListener('click', openSearch);
    searchClose?.removeEventListener('click', closeSearch);
    search.removeEventListener('close', restoreSearchFocus);
    search.removeEventListener('keydown', navigateResults);
    search.removeEventListener('pointerdown', beginBackdrop);
    search.removeEventListener('click', endBackdrop);
    shade.hidden = menu.hidden = close.hidden = searchOpen.hidden = true;
    if (search.open) search.close();
    input.removeEventListener('input', updateResults);
    doc.removeEventListener('keydown', onKey);
    view.removeEventListener('pagehide', onPageHide);
    delete root.dataset.navigationInteracted;
    delete root.dataset.shellEnhanced;
    delete root._finathinkShellCleanup;
  };
  const onPageHide = (event) => { if (!event.persisted) cleanup(); };
  view.addEventListener('pagehide', onPageHide);
  root._finathinkShellCleanup = cleanup;
  return cleanup;
}
