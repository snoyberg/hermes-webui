/* global S, api */
// The Items reader owns no chat state and keeps no data after leaving its view.
window.createItemsView = function(identity, el) {
  const view = el('section');
  view.id = 'itemView';
  view.hidden = true;
  view.setAttribute('aria-label', 'Items');
  let tree, generation = 0;

  function close() {
    generation++;
    tree = null;
    view.replaceChildren();
  }

  function link(item) {
    return el('button', item.title, () => load(item.id));
  }

  function children(label, rows) {
    const section = el('section');
    section.append(el('h3', label));
    if (!rows.length) section.append(el('p', label === 'Top-level Items' ? 'No Items yet.' : 'No child Items.'));
    const list = el('ul');
    for (const item of rows) {
      const row = el('li');
      row.append(link(item));
      list.append(row);
    }
    section.append(list);
    view.append(section);
  }

  function heading(title, id, path = []) {
    const crumbs = el('nav');
    crumbs.setAttribute('aria-label', 'Item path');
    if (id !== null) {
      crumbs.append(el('button', 'All Items', () => load(null)));
      for (const item of path) crumbs.append(el('span', '›'), link(item));
      const current = el('span', title);
      current.setAttribute('aria-current', 'page');
      crumbs.append(el('span', '›'), current);
    }
    const header = el('header');
    const name = el('h2', title);
    name.tabIndex = -1;
    header.append(name, el('button', 'Refresh', () => load(id, true)));
    view.replaceChildren(crumbs, header);
    return name;
  }

  function disclosure(label) {
    const details = el('details');
    details.append(el('summary', label));
    view.append(details);
    return details;
  }

  function revision(brief, events) {
    const section = el('article');
    const event = events.get(brief.revision_event_id);
    section.append(el('small', [`Revision ${brief.revision}`, brief.actor, event?.ingested_at].filter(Boolean).join(' · ')),
      el('p', brief.body), el('small', `Source: ${brief.source ?? 'Unnamed source'} · Event ${brief.source_event_id}`));
    return section;
  }

  function inspect(data) {
    const {item, current_brief: current, briefs, events} = data;
    const seen = new Set([item.id]);
    const path = [];
    for (let ancestor = tree.get(item.parent_id); ancestor && !seen.has(ancestor.id); ancestor = tree.get(ancestor.parent_id)) {
      seen.add(ancestor.id);
      path.push(ancestor);
    }
    const name = heading(item.title, item.id, path.reverse());
    const byEvent = new Map(events.map(event => [event.id, event]));
    const briefSection = el('section');
    briefSection.setAttribute('aria-label', 'Current Brief');
    briefSection.append(el('h3', 'Current Brief'), current ? revision(current, byEvent) : el('p', 'No Brief yet.'));
    view.append(briefSection);
    if (briefs.length) {
      const history = disclosure('Revision history');
      for (const brief of briefs) history.append(revision(brief, byEvent));
    }
    if (events.length) {
      const evidence = disclosure('Evidence');
      for (const event of events) {
        const entry = el('article');
        entry.append(el('strong', event.source ?? event.kind),
          el('p', [`Event ${event.id}`, event.source_actor, event.source_timestamp ?? event.ingested_at].filter(Boolean).join(' · ')),
          el('p', event.body));
        const related = event.item_ids.filter(id => id !== item.id);
        if (related.length) {
          const links = el('div', 'Associated Items:');
          links.className = 'itemAssociations';
          for (const id of related) links.append(link(tree.get(id) ?? {id, title: `Item ${id}`}));
          entry.append(links);
        }
        evidence.append(entry);
      }
    }
    children('Child Items', data.children);
    return name;
  }

  async function load(id, refresh = false) {
    const owner = identity();
    if (!owner || view.hidden) return;
    const ticket = ++generation;
    const current = () => ticket === generation && !view.hidden && owner === identity();
    const url = '/api/workbench/items?' + new URLSearchParams({session_id: S.session.session_id});
    const get = path => api(path, {cache:'no-store', timeoutMs:6500, retries:0, timeoutToast:false, redirect401:false});
    // Never keep the previous item's text visible while changing selection.
    heading('Items', id);
    const status = el('p', 'Loading Items…');
    status.setAttribute('role', 'status');
    view.append(status);
    view.scrollTop = 0;
    try {
      if (refresh || !tree) {
        const result = await get(url);
        if (!current()) return;
        tree = new Map(result.items.map(item => [item.id, item]));
      }
      let name;
      if (id === null) {
        name = heading('Items', null);
        children('Top-level Items', [...tree.values()].filter(item => item.parent_id === null));
      } else {
        const data = await get(url + '&item_id=' + encodeURIComponent(id));
        if (!current()) return;
        if (data.item.id !== id) throw new Error();
        name = inspect(data);
      }
      if (document.activeElement === document.body || view.contains(document.activeElement)) {
        name.focus({preventScroll:true});
      }
    } catch {
      if (!current()) return;
      heading('Items', id);
      const error = el('p', 'Items unavailable. Use Refresh to try again.');
      error.setAttribute('role', 'status');
      view.append(error);
    }
  }

  return {view, open: () => { close(); load(null); }, close};
};
