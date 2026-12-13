/* global S, api, _loadingSessionId */
(() => {
  if (document.currentScript.dataset.enabled !== 'on') return;
  const chat = document.getElementById('mainChat');
  const phone = matchMedia('(max-width: 1050px)');
  const node = (tag, text) => {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  };
  const toggle = node('button', 'Workbench');
  toggle.id = 'wbToggle';
  toggle.hidden = true;
  toggle.setAttribute('aria-controls', 'wbPanel');
  const panel = node('dialog', '');
  panel.id = 'wbPanel';
  panel.setAttribute('aria-label', 'Workbench');
  const title = node('header', 'Rocky');
  const close = node('button', 'Back to chat');
  title.append(close);
  const content = node('div', '');
  panel.append(title, content);
  chat.prepend(toggle, panel);

  const topics = window.createTopicView?.(identity);
  let ordinary = false;
  let revision = null;
  let owner = '';
  let generation = 0;
  let next = 0;
  function layout(open) {
    if (panel.open) panel.close();
    chat.classList.toggle('wbAdjacent', open && !phone.matches);
    toggle.hidden = !revision || (open && !phone.matches);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.textContent = phone.matches ? 'Rocky · Status' : 'Show Workbench';
    if (open) {
      if (phone.matches) panel.showModal();
      else panel.setAttribute('open', ''); // no autofocus while composing
    }
  }
  toggle.onclick = () => { ordinary = false; layout(true); };
  close.onclick = () => {
    ordinary = !phone.matches;
    layout(false);
    toggle.focus();
  };
  panel.oncancel = () => toggle.setAttribute('aria-expanded', 'false');
  phone.onchange = () => layout(Boolean(revision && !ordinary && !phone.matches));

  function clear() {
    revision = null;
    layout(false);
    content.replaceChildren();
  }
  function render(data) {
    if (!data) return clear();
    if (revision === data.updated) return;
    const first = !revision;
    revision = data.updated;
    const parts = [];
    for (const [key, label] of [['attention', 'Needs your attention'], ['active', 'Active'], ['held', 'Held']]) {
      const section = node('section', '');
      section.append(node('h3', label));
      if (key === 'attention' && data[key].length) section.className = 'wbAttention';
      if (!data[key].length) section.append(node('small', 'Nothing here'));
      for (const line of data[key]) section.append(node('p', line));
      parts.push(section);
    }
    parts.push(node('small', 'Last updated ' + new Date(revision * 1000).toLocaleString()));
    content.replaceChildren(...parts);
    if (first) layout(!phone.matches && !ordinary);
  }

  // Recheck ownership before painting, including late responses during navigation.
  function identity() {
    if (document.hidden || _loadingSessionId || !chat.getClientRects().length) return '';
    return S.session?.session_id ? JSON.stringify([S.activeProfile, S.session.profile, S.session.session_id, S.session.created_at]) : '';
  }
  async function sync() {
    const key = identity();
    if (owner !== key) {
      owner = key;
      generation++;
      topics?.update(null, false);
      clear();
      next = 0;
    }
    if (!key || Date.now() < next) return;
    const ticket = generation;
    next = Infinity;
    try {
      const result = await api('/api/workbench?session_id=' + encodeURIComponent(S.session.session_id), {
        cache: 'no-store', timeoutMs: 5000, retries: 0, timeoutToast: false, redirect401: false,
      });
      if (ticket === generation && key === identity()) {
        render(result.panel);
        topics?.update(result.topics, result.items_enabled === true);
      }
    } catch {
      if (ticket === generation) {
        clear();
        topics?.update(null, false);
      }
    } finally {
      if (ticket === generation) next = Date.now() + 3000;
    }
  }
  document.addEventListener('visibilitychange', sync);
  new MutationObserver(sync).observe(document.getElementById('msgInner'), {childList: true});
  // Session loading can clear the old transcript before the next session is ready.
  window.addEventListener('pageshow', sync);
  setInterval(sync, 500);
})();
