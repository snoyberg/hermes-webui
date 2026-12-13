/* global S, _messageRawIdxForSessionIndex, _messageViewportAnchorKeyForMessage,
   _messageSessionIndexBase, api, _transcriptFreshnessSnapshot, _transcriptIsFresh,
   _captureMessageScrollSnapshot, _restoreMessageScrollSnapshotSameFrame */
// A reading lens over the current conversation. Leave the virtualized transcript,
// composer and send/stream lifecycle mounted and owned by the native chat.
window.createTopicView = function(identity) {
  const transcript = document.getElementById('messages');
  const inner = document.getElementById('msgInner');
  function el(tag, text = '', action) {
    const n = document.createElement(tag);
    n.textContent = text;
    if (action) {
      n.type = 'button';
      n.onclick = action;
    }
    return n;
  }
  const bar = el('nav');
  bar.id = 'topicNav';
  bar.setAttribute('aria-label', 'Conversation views');
  const chat = el('button', 'Chat', () => show('chat'));
  chat.id = 'topicChat';
  const browse = el('button', 'Topics', () => show('list'));
  browse.id = 'topicBrowse';
  const itemsButton = el('button', 'Items', () => show('items'));
  itemsButton.hidden = true;
  bar.append(chat, browse, itemsButton);
  const view = el('section');
  view.id = 'topicView';
  view.setAttribute('aria-label', 'Topics');
  bar.hidden = view.hidden = true;
  const items = window.createItemsView?.(identity, el) ?? {view: el('section')};
  transcript.before(bar, view, items.view);

  let data, owner, selected, revision;
  let mode = 'chat', scope = 'Active', grouping = 'List';
  let generation = 0, filterChanged;
  let itemsOwner = '';
  const byIndex = new Map();
  const labels = new Map();
  const digests = new WeakMap();
  const current = () => data && owner === identity() && data.created_at === S.session?.created_at;
  let covered;
  function preserveChat(change) {
    if (transcript.clientHeight) covered = {owner: identity(), snapshot: _captureMessageScrollSnapshot()};
    change();
    if (transcript.clientHeight && covered) {
      const {owner, snapshot} = covered;
      covered = null;
      if (owner && owner === identity()) _restoreMessageScrollSnapshotSameFrame(snapshot);
    }
  }
  function show(next, id) {
    if (next === 'items' && (!itemsOwner || itemsOwner !== identity())) return;
    if (next !== 'items' && next !== 'chat' && !current()) return;
    if (mode === 'items' && next !== 'items') items.close();
    mode = next;
    selected = id;
    preserveChat(draw);
    if (mode === 'chat') decorate();
    if (mode === 'items') items.open();
    view.scrollTop = 0;
  }
  function select(label, values, value, change) {
    const field = el('select');
    field.setAttribute('aria-label', label);
    for (const item of values) field.add(new Option(item, item));
    field.value = value;
    field.onchange = () => { change(field.value); list(); };
    return field;
  }
  function list() {
    const states = ['Active', 'Deferred', 'Monitoring', 'Exploring', 'Completed', 'All'];
    const controls = el('div');
    controls.append(select('State', states, scope, v => { scope = v; }),
      select('Group by', ['List', 'Project'], grouping, v => { grouping = v; }));
    view.replaceChildren(controls);
    const paths = new Map();
    function branch(path) {
      let parent = view, key = '';
      for (const part of path ? path.split(' / ') : []) {
        key += ' / ' + part;
        if (!paths.has(key)) {
          const branch = el('details');
          branch.open = true;
          branch.append(el('summary', part));
          parent.append(branch);
          paths.set(key, branch);
        }
        parent = paths.get(key);
      }
      return parent;
    }
    if (grouping === 'Project') {
      for (const project of data.projects || []) {
        const button = el('button', 'Project brief', () => show('project', project.id));
        button.setAttribute('aria-label', 'Project brief: ' + project.path);
        branch(project.path).append(button);
      }
    }
    for (const topic of data.topics) {
      if (scope !== 'All' && scope !== topic.state) continue;
      const projects = topic.projects.length ? topic.projects : ['Unassigned'];
      for (const path of grouping === 'Project' ? new Set(projects) : ['']) {
        branch(path).append(topicRow(topic, scope === 'All'));
      }
    }
    if (!view.querySelector('.topicRow')) view.append(el('p', 'No topics in this state.'));
    view.append(el('small', 'Updated ' + new Date(data.updated_at * 1000).toLocaleString()));
  }
  function topicRow(topic, showState) {
    const row = el('button', '', () => show('brief', topic.id));
    row.className = 'topicRow';
    if (showState) row.append(el('small', topic.state));
    row.append(el('strong', topic.title), el('span', topic.summary));
    return row;
  }
  function projectBrief() {
    const project = data.projects?.find(p => p.id === selected);
    if (!project) return show('list');
    view.append(el('small', 'Project brief'), el('h2', project.path));
    brief(project);
    const below = path => path.startsWith(project.path + ' / ');
    const children = data.projects.filter(p => below(p.path));
    if (children.length) view.append(el('h3', 'Subprojects'));
    for (const child of children) {
      view.append(el('button', child.path, () => show('project', child.id)));
    }
    view.append(el('h3', 'Topics · All states'));
    for (const topic of data.topics) {
      if (topic.projects.some(path => path === project.path || below(path))) view.append(topicRow(topic, true));
    }
  }
  function brief(topic) {
    view.append(el('p', topic.summary));
    for (const [key, heading] of [['request','Request'], ['approved','Approved'],
      ['proposed','Proposed'], ['work','Work'], ['evidence','Evidence'], ['links','Links']]) {
      if (!(key in topic)) continue;
      const lines = [].concat(topic[key]).filter(Boolean);
      view.append(el('h3', heading));
      if (!lines.length) view.append(el('p', '—'));
      for (const line of lines) {
        if (key !== 'links') view.append(el('p', line));
        else {
          const a = el('a', line);
          a.href = line;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          view.append(a);
        }
      }
    }
  }
  function draw() {
    filterChanged = null;
    view.hidden = mode === 'chat' || mode === 'items';
    items.view.hidden = mode !== 'items';
    transcript.classList.toggle('topicCovered', mode !== 'chat');
    chat.textContent = mode === 'filter' ? 'All messages' : 'Chat';
    chat.setAttribute('aria-pressed', String(mode === 'chat'));
    browse.setAttribute('aria-pressed', String(!view.hidden));
    itemsButton.setAttribute('aria-pressed', String(mode === 'items'));
    view.replaceChildren();
    if (view.hidden) return;
    if (mode === 'list') return list();
    if (mode === 'project') return projectBrief();
    const topic = data.topics.find(t => t.id === selected);
    if (!topic) return show('list');
    view.append(el('small', topic.state), el('h2', topic.title));
    if (mode === 'brief') {
      view.append(el('button', 'Show messages', () => show('filter', topic.id)),
        el('p', topic.projects.join(' · ')));
      return brief(topic);
    }
    view.append(el('button', 'Topic brief', () => show('brief', topic.id)),
      el('p', 'Filtered history · Sending still uses the full conversation.'));
    const results = el('div');
    view.append(results);
    filter(topic, results);
  }

  // Refuse shifted, edited, display-only or unloaded references. Never guess
  // an index from the visible order, which excludes tools and older pages.
  function message(index) {
    return S.messages?.[_messageRawIdxForSessionIndex(index)];
  }
  async function verified(index, lookup = message) {
    const m = lookup(index);
    if (!m || typeof m.content !== 'string' || !crypto.subtle || !_messageIsRenderable(m) || m._source === 'process_wakeup') return null;
    const { role, content } = m;
    let cached = digests.get(m);
    if (!cached || role !== cached.role || content !== cached.content) {
      const bytes = new TextEncoder().encode(role + '\0' + content);
      const digest = crypto.subtle.digest('SHA-256', bytes).then(buf =>
        Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join(''));
      cached = {role, content, digest};
      digests.set(m, cached);
    }
    const hex = await cached.digest;
    return current() && data.message_hashes[index] === hex && lookup(index) === m &&
      m.role === role && m.content === content ? m : null;
  }
  function chips(index) {
    const group = el('span');
    group.className = 'topicLabel';
    for (const topic of byIndex.get(index)) {
      group.append(el('button', topic.title, () => show('filter', topic.id)));
    }
    return group;
  }
  async function filter(topic, results, older = null) {
    const indices = [...new Set(topic.messages)].sort((a,b) => a-b);
    const snapshot = indices.map(i => {
      const m = message(i);
      const role = m?.role, content = m?.content, source = m?._source;
      return () => message(i) !== m || role !== m?.role || content !== m?.content || source !== m?._source;
    });
    const base = _messageSessionIndexBase();
    const changed = () => base !== _messageSessionIndexBase() || snapshot.some(check => check());
    filterChanged = changed;
    const lookup = i => i < base ? older?.get(i) : message(i);
    const rows = await Promise.all(indices.map(i => verified(i, lookup)));
    if (!current() || !results.isConnected) return;
    if (changed()) return draw();
    results.replaceChildren();
    if (!indices.length) results.append(el('p', 'No messages labeled yet.'));
    if (rows.includes(null)) results.append(el('p', 'Some references are unloaded or no longer match.'));
    if (!older && indices.some(i => i < base)) {
      const load = el('button', 'Load older messages', async () => {
        load.disabled = true;
        try {
          // A native full load replaces the tail and consumes its paging cursor.
          // Keep only requested older rows, scoped to this filter instance.
          const before = _transcriptFreshnessSnapshot();
          const response = await api(`/api/session?session_id=${encodeURIComponent(data.session_id)}&messages=1&resolve_model=0&msg_limit=all`,
            {timeoutMs:120000, cache:'no-store'});
          if (!current() || !results.isConnected) return;
          const session = response?.session;
          if (!_transcriptIsFresh(before) || changed() || session?.session_id !== data.session_id ||
              session.profile !== data.profile || session.created_at !== data.created_at ||
              !Array.isArray(session.messages) || session._messages_truncated) throw new Error();
          const history = new Map();
          for (const i of indices) if (i < base) history.set(i, session.messages[i]);
          await filter(topic, results, history);
        } catch {
          load.textContent = 'Retry loading history';
          load.disabled = false;
        }
      });
      results.append(load);
    }
    rows.forEach((m, i) => {
      if (!m) return;
      const row = el('article');
      const user = m.role === 'user';
      const text = user ? _stripAttachedFilesMarkerForDisplay(_stripWorkspaceDisplayPrefix(msgContent(m)))
        : window._extractInlineThinkingFromContentForRender(msgContent(m), '').content;
      row.append(el('strong', user ? 'You' : 'Assistant'), el('p', text), chips(indices[i]));
      results.append(row);
    });
  }
  async function decorate() {
    if (!current()) return;
    if (filterChanged?.()) draw();
    // A display:none transcript has no browser scroll anchoring on mobile.
    // Defer growth until Chat is laid out again and its reader is restored.
    if (mode !== 'chat') return;
    const ticket = ++generation;
    for (const [row, group] of labels) {
      if (!inner.contains(row) || !row.contains(group)) labels.delete(row);
    }
    const rows = inner.querySelectorAll('.msg-row[data-role="user"], .assistant-segment:not([hidden])');
    // Resolve hashes before measuring: reader input during verification wins.
    const changes = [];
    for (const row of rows) {
      const index = Number(row.dataset.sessionMsgIdx);
      const m = row.dataset.sessionMsgIdx && byIndex.has(index) && await verified(index);
      if (ticket !== generation || mode !== 'chat' || !current()) return;
      if (!m || row.dataset.messageAnchorKey !== _messageViewportAnchorKeyForMessage(m)) {
        if (labels.has(row)) changes.push(() => {
          labels.get(row)?.remove();
          labels.delete(row);
        });
      } else if (!labels.has(row)) {
        const {role, content} = m;
        changes.push(() => {
          if (!inner.contains(row) || message(index) !== m || m.role !== role || m.content !== content ||
              Number(row.dataset.sessionMsgIdx) !== index || row.dataset.messageAnchorKey !== _messageViewportAnchorKeyForMessage(m)) return;
          const group = chips(index);
          row.append(group);
          labels.set(row, group);
        });
      }
    }
    if (changes.length) preserveChat(() => changes.forEach(apply => apply()));
  }
  new MutationObserver(decorate).observe(inner, {childList:true});
  function update(next, itemsEnabled) {
    if ((!next?.topics.length && !next?.projects?.length) || next.session_id !== S.session?.session_id ||
        next.profile !== S.session.profile || next.created_at !== S.session.created_at) next = null;
    const nextOwner = itemsEnabled && items.open ? identity() : '';
    if (itemsOwner && nextOwner !== itemsOwner && mode === 'items') show('chat');
    itemsOwner = nextOwner;
    bar.hidden = !next && !itemsOwner;
    browse.hidden = !next;
    itemsButton.hidden = !itemsOwner;
    itemsButton.setAttribute('aria-pressed', String(mode === 'items'));
    chat.setAttribute('aria-pressed', String(mode === 'chat'));
    const key = next && JSON.stringify(next);
    if (!next && !data) return;
    if (key === revision && current()) return decorate();
    generation++;
    preserveChat(() => replace(next, key));
  }
  function replace(next, key) {
    for (const group of labels.values()) group.remove();
    labels.clear();
    byIndex.clear();
    owner = identity();
    revision = key;
    data = next;
    if (!next) {
      scope = 'Active';
      grouping = 'List';
      if (mode !== 'items') mode = 'chat';
      return draw();
    }
    for (const topic of data.topics) {
      for (const index of new Set(topic.messages)) {
        if (!byIndex.has(index)) byIndex.set(index, []);
        byIndex.get(index).push(topic);
      }
    }
    draw();
    decorate();
  }
  return {update};
};
