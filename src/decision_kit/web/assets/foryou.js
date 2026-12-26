// The «For you» list: every page, question and task that waits for the human, from foryou.json.
// ForYou.mount(element) draws it and keeps it up to date. ForYou.next(path) names the next open round after `path`.
const ForYou = (() => {
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  const plural = (n, word) => n + ' ' + word + (n === 1 ? '' : 's');
  const UNDO = 4000; // an answer in the list goes out after this time, so a wrong tap can be taken back
  let root, base = '', data = null, drawn = '';
  const waiting = new Map(); // number -> { answer, at, timer }: tapped, not sent yet
  const open = new Set(); // numbers whose detail or note field is open
  // What the server does not have yet, by number: { note, answer, at }. It survives a reload and a time without network.
  const DRAFTS = 'decide:for-you:drafts';
  let drafts = {}, stored = true;
  const read = () => { try { if (stored) drafts = JSON.parse(localStorage.getItem(DRAFTS)) || {}; } catch {} };
  read();
  function keep(n, change) {
    read(); // another tab can have drafts of its own
    if (change) drafts[n] = { ...drafts[n], ...change }; else delete drafts[n];
    try { localStorage.setItem(DRAFTS, JSON.stringify(drafts)); } catch { stored = false; } // no storage: this tab keeps them
  }
  let lastVisit = '';
  try {
    lastVisit = localStorage.getItem('decide:for-you') || '';
    // The next visit marks what is new since this one. A reload within a minute keeps the marks.
    addEventListener('pagehide', () => localStorage.setItem('decide:for-you', new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString()));
  } catch {} // Private browsing can disable storage.

  async function load() {
    const r = await fetch(base + 'foryou.json');
    if (!r.ok) throw new Error('foryou.json: ' + r.status);
    data = await r.json();
    draw();
    return data;
  }

  const day = by => {
    const d = new Date(by + 'T12:00'), today = new Date(); today.setHours(12, 0, 0, 0);
    const left = Math.round((d - today) / 864e5);
    return left < 0 ? 'was due ' + d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long' }) : left === 0 ? 'today' : left === 1 ? 'tomorrow'
      : 'by ' + d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long' });
  };
  const isNew = r => lastVisit && r.at > lastVisit;
  const title = r => '<div class="t">' + (isNew(r) ? '<span class="new" role="img" aria-label="new"></span>' : '') + esc(r.title) + '</div>';
  const meta = parts => { const m = parts.filter(Boolean).join(' · '); return m ? '<div class="m">' + m + '</div>' : ''; };

  // The first picture of a page. Only the cards of a wide screen show it.
  const picture = r => '<span class="im"' + (r.picture ? ' style="background-image:url(&quot;' + esc(base + r.url + r.picture.split('/').map(encodeURIComponent).join('/')) + '&quot;)"' : '') + '>' + (r.picture ? '' : 'No picture') + '</span>';
  function round(r) {
    const progress = r.picked ? r.picked + ' of ' + r.questions + ' answered, not sent' : r.questions ? plural(r.questions, 'question') : 'to read';
    return '<a class="i" href="' + esc(base + r.url) + '">' + picture(r) + '<span class="n">' + r.n + '</span>' + title(r) +
      '<span class="go" aria-hidden="true">›</span>' + meta([r.urgent && '<span class="urgent">Urgent</span>', progress, r.minutes + '\u00a0min']) + '</a>';
  }

  // A question or a task: details and a note open in place.
  function line(r) {
    const n = r.n, isOpen = open.has(n), pending = waiting.get(n), ask = r.kind === 'ask';
    const more = r.detail || r.link;
    let html = '<div class="i"><span class="n">' + n + '</span>' +
      (more ? '<button class="t" style="text-align:left" onclick="ForYou.toggle(' + n + ')">' + title(r) + '</button>' : title(r));
    if (pending) {
      const what = pending.answer === 'note' ? 'Note' : pending.answer === 'done' ? 'Done' : pending.answer;
      return html + '<button class="b" style="grid-column:3;grid-row:1/3" onclick="ForYou.undo(' + n + ')">Undo</button><div class="m was">' + esc(what) + ' ✓</div></div>';
    }
    if (r.kind === 'todo') html += '<button class="box" aria-label="Done: ' + esc(r.title) + '" onclick="ForYou.answer(' + n + ',\'done\')"></button>';
    html += meta([r.urgent && '<span class="urgent">Urgent</span>', esc(r.where), r.minutes && r.minutes + ' min',
      r.by && '<span class="' + (day(r.by).startsWith('by') ? '' : 'due') + '">' + day(r.by) + '</span>']);
    if (isOpen && r.detail) html += '<div class="more">' + esc(r.detail) + '</div>';
    if (isOpen && r.link) html += '<a class="more" href="' + esc(r.link) + '" target="_blank" rel="noopener">Open the link ↗</a>';
    if (ask) html += '<div class="yn">' + r.options.map((o, i) =>
      '<button class="b' + (o === r.recommend ? ' rec' : '') + '" onclick="ForYou.option(' + n + ',' + i + ')">' + esc(o) + (o === r.recommend ? ' ★' : '') + '</button>').join('') +
      '<button class="b" onclick="ForYou.note(' + n + ')">Note</button></div>';
    else if (isOpen && r.kind === 'todo') html += '<div class="yn"><button class="b" onclick="ForYou.note(' + n + ')">Note</button></div>';
    if (open.has('note' + n)) html += '<div class="say"><textarea id="note-' + n + '" aria-label="Note for ' + n + '" placeholder="Note for the agent" oninput="ForYou.type(' + n + ', this.value)"></textarea>' +
      '<button class="b main" onclick="ForYou.answer(' + n + ',\'note\')">Send the note</button></div>';
    return html + '</div>';
  }

  function finished(r) {
    const what = r.kind === 'round' ? (r.closed ? r.answer : r.step ? r.step.text + (r.step.done ? ' ✓' : ' …') : 'Sent') : r.answer === 'done' ? 'Done' : r.answer === 'note' ? 'Note sent' : r.answer;
    const line = '<span class="n">' + r.n + '</span><div class="t">' + esc(r.title) + '</div>';
    if (r.kind === 'round') return '<a class="i" href="' + esc(base + r.url) + '">' + line + meta([esc(what), r.ended.slice(11, 16)]) + '</a>';
    return '<div class="i">' + line + (r.read ? '' : '<button class="b" style="grid-column:3;grid-row:1/3" onclick="ForYou.reopen(' + r.n + ')">Undo</button>') +
      meta([esc(what), r.note && '«' + esc(r.note) + '»', r.ended.slice(11, 16)]) + '</div>';
  }

  const group = (name, rows, draw) => rows.length ? '<h2>' + name + '</h2><div class="g">' + rows.map(draw).join('') + '</div>' : '';
  const fold = (name, rows, draw, key) => rows.length ? '<details' + (open.has(key) ? ' open' : '') + ' ontoggle="ForYou.fold(\'' + key + '\', this.open)"><summary>' +
    name + ' (' + rows.length + ')</summary><div class="g">' + rows.map(draw).join('') + '</div></details>' : '';

  function draw() {
    if (!root || !data) return;
    const { answer, todo, others, done } = data, count = answer.length + todo.length;
    const minutes = answer.reduce((sum, r) => sum + (r.minutes || 0), 0), fresh = [...answer, ...todo].filter(isNew).length;
    const html = '<h1>For you</h1><div class="sum">' + (count ? count + ' open' + (minutes ? ' · about ' + minutes + ' min to answer' : '') + (fresh ? ' · ' + fresh + ' new' : '')
      : 'Nothing waits for you.') + '</div>' + '<div class="answers">' + group('Answer', answer, r => r.kind === 'round' ? round(r) : line(r)) + '</div><div class="jobs">' + group('Do by hand', todo, line) +
      '<div class="folds">' + fold('Waiting for others', others, line, 'others') + fold('Done today', done, finished, 'done') +
      '<a class="all" href="' + esc(base) + 'all">All pages</a></div></div>';
    if (html === drawn) return;
    const field = document.activeElement?.closest?.('.fy textarea');
    root.innerHTML = drawn = html;
    root.querySelectorAll('textarea').forEach(t => { t.value = drafts[t.id.slice(5)]?.note || ''; });
    if (field) document.getElementById(field.id)?.focus({ preventScroll: true });
  }

  const post = (n, body, keepalive = false) => fetch(base + 'foryou/' + n, { method: 'POST', keepalive, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  async function deliver(n, keepalive) {
    const tap = waiting.get(n), { answer } = tap;
    clearTimeout(tap.timer);
    read();
    if (drafts[n]?.at !== tap.at) { waiting.delete(n); draw(); return; } // another tab took it back, sent it, or sends it later
    const note = drafts[n].note;
    try {
      const r = await post(n, note === undefined ? { answer } : { answer, note }, keepalive);
      if (!r.ok && r.status !== 409) throw new Error(r.status);
      if (!r.ok && note) alert('Question ' + n + ' was closed meanwhile. Your note was not sent:\n\n' + note);
      waiting.delete(n); open.delete(n); open.delete('note' + n); keep(n, null);
    } catch { waiting.set(n, { ...tap, timer: setTimeout(() => deliver(n), UNDO) }); return; } // offline: try again
    await load().catch(() => {});
  }
  function answer(n, value, wait = UNDO) {
    if (value === 'note' && !drafts[n]?.note?.trim()) return;
    const at = Date.now(); // names this tap: only the tab with the newest one sends
    keep(n, { answer: value, at });
    waiting.set(n, { answer: value, at, timer: setTimeout(() => deliver(n), wait) });
    draw();
  }
  // The taps of an earlier page. That page sent them when it closed, if it could: then the line is gone from the list,
  // and the server gets the same answer once more.
  function resume() {
    read();
    const lines = data && [...data.answer, ...data.todo, ...data.others].map(r => r.n);
    for (const [n, draft] of Object.entries(drafts)) if (draft.answer) answer(+n, draft.answer, !lines || lines.includes(+n) ? UNDO : 0);
  }
  addEventListener('pagehide', () => waiting.forEach((_, n) => deliver(n, true)));
  // A new list replaces the note field, and that would stop a dictation. So it waits for a minute without typing.
  let typed = 0;
  const refresh = () => { if (!document.hidden && root && Date.now() - typed > 60000) load().catch(() => {}); };
  for (const event of ['visibilitychange', 'focus', 'online', 'pageshow']) addEventListener(event, refresh);
  setInterval(refresh, 15000);

  return {
    mount(element) {
      root = element;
      root.classList.add('fy');
      read(); // the list can open long after the page
      for (const n in drafts) if (drafts[n].note && !drafts[n].answer) open.add('note' + n);
      return load().finally(resume);
    },
    answer,
    option: (n, i) => answer(n, [...data.answer].find(r => r.n === n).options[i]),
    type(n, note) { typed = Date.now(); keep(n, { note }); },
    undo(n) { clearTimeout(waiting.get(n)?.timer); waiting.delete(n); keep(n, { answer: undefined, at: undefined }); draw(); },
    reopen: n => post(n, { answer: null, closed: data.done.find(r => r.n === n)?.closed }).then(load),
    toggle(n) { if (open.has(n)) open.delete(n); else open.add(n); draw(); },
    note(n) { typed = Date.now(); open.add('note' + n); draw(); document.getElementById('note-' + n)?.focus(); }, // in the tap, so the phone opens its keyboard
    fold(key, isOpen) { if (isOpen) open.add(key); else open.delete(key); },
    // The open rounds in the order of the list. `next` starts after `path` and wraps.
    async rounds(options) { if (options) base = options.base; return (data && root ? data : await load()).answer.filter(r => r.kind === 'round'); },
    async next(path, step = 1, options = null) {
      const rows = await this.rounds(options), at = rows.findIndex(r => r.url === path);
      const rest = rows.filter(r => r.url !== path);
      if (at < 0 || step > 0) return rest[Math.max(0, at) % (rest.length || 1)];
      return rest[(at - 1 + rest.length) % (rest.length || 1)];
    },
  };
})();
