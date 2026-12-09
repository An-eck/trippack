// Фронтенд TripPack: кожен пункт меню звертається до окремого мікросервісу через API Gateway.
const API = { auth: '/api/auth', packing: '/api/packing', catalog: '/api/catalog', analytics: '/api/analytics', weather: '/api/weather' };
const CAT = { clothes: 'Одяг', tech: 'Техніка', documents: 'Документи', hygiene: 'Гігієна', medicine: 'Аптечка', food: 'Їжа', gear: 'Спорядження', other: 'Інше' };
const TYPES = { beach: 'Море', business: 'Ділова', hiking: 'Похід', ski: 'Гірськолижна', city: 'Місто', camping: 'Кемпінг' };
const app = document.getElementById('app');
let tokens = null;
try { tokens = JSON.parse(sessionStorage.getItem('tp_tokens')); } catch (e) { tokens = null; }

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const opts = (obj, sel) => Object.entries(obj).map(([k, v]) => `<option value="${k}" ${k === sel ? 'selected' : ''}>${v}</option>`).join('');

async function call(service, path, { method = 'GET', body } = {}, retry = true) {
  const headers = { 'Content-Type': 'application/json' };
  if (tokens) headers.Authorization = `Bearer ${tokens.access_token}`;
  const r = await fetch(API[service] + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (r.status === 401 && tokens && retry) {            // спроба оновити access-токен
    const rr = await fetch(API.auth + '/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: tokens.refresh_token }) });
    if (rr.ok) { saveTokens(await rr.json()); return call(service, path, { method, body }, false); }
    logout(); throw new Error('Сесія завершилась');
  }
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : (r.status === 422 ? 'Некоректні дані (422)' : 'Помилка запиту'));
  return data;
}
function saveTokens(t) { tokens = t; try { sessionStorage.setItem('tp_tokens', JSON.stringify(t)); } catch (e) {} }
function logout() {
  if (tokens) fetch(API.auth + '/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: tokens.refresh_token }) });
  tokens = null; try { sessionStorage.removeItem('tp_tokens'); } catch (e) {}
  renderLogin();
}

// ---------- автентифікація ----------
const AUTH_ERR = m => ({
  'Invalid username or password': 'Невірний логін або пароль. Логін — це те, що ви вказали в полі «Логін» при реєстрації (не email).',
  'User with this email or username already exists': 'Користувач з таким логіном або email уже є — спробуйте увійти.',
}[m] || (/422|value|string|pattern|password/i.test(m) ? 'Перевірте поля: email у форматі name@mail.com, логін — латиниця/цифри (від 3 символів), пароль — від 8 символів.' : m));
function renderLogin(msg = '') {
  document.getElementById('nav').classList.add('hidden'); document.getElementById('user').textContent = '';
  app.innerHTML = `<div class="card" style="max-width:420px;margin:40px auto">
    <form id="fl" autocomplete="on"><h2>Вхід</h2>
    <div class="row"><input id="lu" name="username" autocomplete="username" placeholder="Логін" required></div>
    <div class="row"><input id="lp" name="password" type="password" autocomplete="current-password" placeholder="Пароль" required></div>
    <div class="row"><button class="primary" type="submit">Увійти</button></div></form>
    <hr><form id="fr" autocomplete="on"><h3>Реєстрація</h3>
    <div class="row"><input id="re" type="email" name="email" autocomplete="email" placeholder="Email" required>
      <input id="ru" name="new-username" autocomplete="off" placeholder="Логін (латиницею)" required></div>
    <div class="row"><input id="rn" name="name" autocomplete="name" placeholder="Ім'я">
      <input id="rp" name="new-password" type="password" autocomplete="new-password" placeholder="Пароль (від 8 символів)" required></div>
    <div class="row"><button class="primary" type="submit">Зареєструватися</button></div></form>
    <p class="error">${esc(msg)}</p></div>`;
  fl.onsubmit = async e => { e.preventDefault();
    try { saveTokens(await call('auth', '/login', { method: 'POST', body: { username: lu.value.trim(), password: lp.value } })); start(); }
    catch (err) { renderLogin(AUTH_ERR(err.message)); }
  };
  fr.onsubmit = async e => { e.preventDefault();
    const u = ru.value.trim();
    try { await call('auth', '/register', { method: 'POST', body: { email: re.value.trim(), username: u, full_name: rn.value.trim(), password: rp.value } });
      saveTokens(await call('auth', '/login', { method: 'POST', body: { username: u, password: rp.value } })); start(); }
    catch (err) { renderLogin(AUTH_ERR(err.message)); }
  };
}

let me = null;
async function start() {
  me = await call('auth', '/me');
  document.getElementById('nav').classList.remove('hidden');
  document.getElementById('user').innerHTML = `${esc(me.full_name || me.username)} · ${me.role} · <button class="link" id="lo">Вийти</button>`;
  document.getElementById('lo').onclick = logout;
  show('trips');
}
document.querySelectorAll('#nav button').forEach(b => b.onclick = () => show(b.dataset.view));
function show(view) {
  document.querySelectorAll('#nav button').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  ({ trips: () => renderTrips(false), templates: () => renderTrips(true), catalog: renderCatalog, analytics: renderAnalytics, profile: renderProfile })[view]();
}

// ---------- поїздки (packing-service) ----------
async function renderTrips(templates) {
  const trips = await call('packing', `/trips?templates=${templates}`);
  app.innerHTML = `${templates ? '' : `<div class="card"><h2>Нова поїздка</h2><div class="row">
      <input id="tt" placeholder="Назва"><input id="td" placeholder="Місто (для прогнозу погоди)">
      <select id="ty">${opts(TYPES, 'city')}</select><input id="ts" type="date"><input id="te" type="date">
      <label><input type="checkbox" id="ta" checked> заповнити автоматично</label>
      <button class="primary" id="tc">Створити</button></div><p class="error" id="terr"></p></div>`}
    <div class="grid">${trips.map(t => `<div class="card trip" data-id="${t.id}"><h3>${esc(t.title)}</h3>
      <div class="muted">${esc(t.destination)} · ${TYPES[t.trip_type] || t.trip_type} ${t.start_date ? '· ' + t.start_date : ''}</div>
      <div class="muted">${t.items_packed}/${t.items_total} спаковано</div><div class="bar"><div style="width:${t.progress}%"></div></div></div>`).join('')
      || '<p class="muted">Поки порожньо.</p>'}</div>`;
  document.querySelectorAll('.trip').forEach(el => el.onclick = () => renderTrip(+el.dataset.id));
  if (!templates) document.getElementById('tc').onclick = async () => {
    try { const t = await call('packing', '/trips', { method: 'POST', body: { title: tt.value, destination: td.value, trip_type: ty.value,
        start_date: ts.value || null, end_date: te.value || null, auto_fill: ta.checked } }); renderTrip(t.id); }
    catch (e) { terr.textContent = e.message; }
  };
}

let hidePacked = false;
const tripDays = t => t.start_date && t.end_date ? Math.max(1, Math.round((new Date(t.end_date) - new Date(t.start_date)) / 864e5) + 1) : 3;
const ITEM_ROW = (i, canEdit) => `
      <tr class="item ${i.packed ? 'packed' : ''}" data-row="${i.id}">
      <td><span class="chk" role="checkbox" aria-checked="${i.packed}" data-pack="${i.id}" ${canEdit ? 'tabindex="0"' : 'aria-disabled="true"'}>✓</span></td>
      <td class="name">${esc(i.name)}<span class="took">взято ✓</span></td><td class="qty">× ${i.quantity}</td>
      <td><select data-used="${i.id}" title="Після поїздки: чи знадобилась річ"><option value="">знадобилось?</option><option value="true" ${i.used === true ? 'selected' : ''}>так</option><option value="false" ${i.used === false ? 'selected' : ''}>ні</option></select></td>
      <td class="del">${canEdit ? `<button class="link" data-del="${i.id}">видалити</button>` : ''}</td></tr>`;

async function renderTrip(id, filter = '') {
  const t = await call('packing', `/trips/${id}${filter ? '?category=' + filter : ''}`);
  const groups = {};
  t.items.forEach(i => (groups[i.category] = groups[i.category] || []).push(i));
  const order = Object.keys(CAT).filter(c => groups[c]).concat(Object.keys(groups).filter(c => !CAT[c]));
  app.innerHTML = `<div class="card"><button class="link" id="back">← назад</button>
    <h2>${esc(t.title)}</h2><div class="muted">${esc(t.destination)} · ${TYPES[t.trip_type]}${t.start_date ? ' · ' + t.start_date + (t.end_date ? ' — ' + t.end_date : '') : ''}</div>
    <div class="pack-head"><div><span class="pack-big" id="pk-n">${t.items_packed}</span> з <span id="pk-t">${t.items_total}</span> речей уже у валізі</div>
      <label class="switch"><input type="checkbox" id="hp" ${hidePacked ? 'checked' : ''}> показати лише те, що ще не взято</label></div>
    <div class="bar big"><div id="pk-bar" style="width:${t.progress}%"></div></div>
    <p class="muted" style="margin:8px 0 0">Натискайте на рядок, щоб позначити річ як взяту — вона підсвітиться зеленим.</p>
    <div class="row" style="margin-top:14px">Фільтр: <select id="flt"><option value="">усі категорії</option>${opts(CAT, filter)}</select>
      ${t.can_edit ? `<button class="link" id="af">+ обов’язкові речі</button><button class="link" id="pa">спакувати все</button>` : ''}
      <button class="link" id="cp">копіювати для нової поїздки</button><button class="link" id="tpl">зберегти як шаблон</button></div>
    ${t.can_edit ? `<div class="row"><input id="in" placeholder="Річ"><select id="ic">${opts(CAT, 'other')}</select>
      <input id="iq" type="number" min="1" value="1" style="width:70px"><button class="primary" id="ia">Додати</button></div>` : ''}
    </div>
    <div class="card" id="wx"><h3>🌤️ Погода</h3><p class="muted">Завантажую прогноз…</p></div>
    <div id="lists" class="${hidePacked ? 'hide-packed' : ''}">
    ${order.map(c => { const items = groups[c]; const done = items.filter(i => i.packed).length;
      return `<div class="card cat ${done === items.length ? 'all-done' : ''}" data-cat="${c}"><h3>${CAT[c] || c} <span class="muted"><span class="cat-n">${done}</span>/${items.length}</span><span class="cat-done">усе взято 🎉</span></h3>
      <table class="items"><colgroup><col class="c-chk"><col><col class="c-qty"><col class="c-used"><col class="c-del"></colgroup>${items.map(i => ITEM_ROW(i, t.can_edit)).join('')}</table></div>`; }).join('')
      || '<div class="card"><p class="muted">Список порожній — додайте речі вручну або з підказок нижче.</p></div>'}
    </div>
    ${t.can_edit ? '<div class="card" id="more"><h3>Ще можна взяти</h3><p class="muted">Завантажую підказки…</p></div>' : ''}
    <div class="card"><h3>Спільний доступ</h3><div class="row"><input id="su" placeholder="Логін користувача">
      <label><input type="checkbox" id="se" checked> може редагувати</label><button class="primary" id="sb">Поділитися</button></div><p class="muted" id="sm"></p></div>`;
  back.onclick = () => show('trips');
  flt.onchange = () => renderTrip(id, flt.value);
  hp.onchange = () => { hidePacked = hp.checked; document.getElementById('lists').classList.toggle('hide-packed', hidePacked); };

  // позначка «взяла»: миттєво змінюємо вигляд, потім зберігаємо в packing-service
  const counters = () => {
    const rows = [...document.querySelectorAll('tr.item')], packed = rows.filter(r => r.classList.contains('packed')).length;
    const total = filter ? t.items_total : rows.length, n = filter ? t.items_packed : packed;
    if (!filter) { document.getElementById('pk-n').textContent = n; document.getElementById('pk-t').textContent = total;
      document.getElementById('pk-bar').style.width = (total ? Math.round(100 * n / total) : 0) + '%'; }
    document.querySelectorAll('.card.cat').forEach(card => { const r = [...card.querySelectorAll('tr.item')], d = r.filter(x => x.classList.contains('packed')).length;
      card.querySelector('.cat-n').textContent = d; card.classList.toggle('all-done', d === r.length); });
  };
  const toggle = async row => {
    if (!t.can_edit) return;
    const itemId = row.dataset.row, now = !row.classList.contains('packed');
    row.classList.toggle('packed', now); row.querySelector('.chk').setAttribute('aria-checked', now); counters();
    try { await call('packing', `/trips/${id}/items/${itemId}`, { method: 'PATCH', body: { packed: now } }); }
    catch (e) { row.classList.toggle('packed', !now); counters(); alert(e.message); }
  };
  document.querySelectorAll('tr.item').forEach(row => {
    row.onclick = e => { if (e.target.closest('select, button')) return; toggle(row); };
    row.querySelector('.chk').onkeydown = e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); toggle(row); } };
  });
  document.querySelectorAll('[data-used]').forEach(el => el.onchange = async () => { if (el.value) await call('packing', `/trips/${id}/items/${el.dataset.used}`, { method: 'PATCH', body: { used: el.value === 'true' } }); });
  document.querySelectorAll('[data-del]').forEach(el => el.onclick = async () => { await call('packing', `/trips/${id}/items/${el.dataset.del}`, { method: 'DELETE' }); renderTrip(id, filter); });
  if (t.can_edit) {
    ia.onclick = async () => { if (!in_().value) return; await call('packing', `/trips/${id}/items`, { method: 'POST', body: { name: in_().value, category: ic.value, quantity: +iq.value } }); renderTrip(id, filter); };
    document.getElementById('in').onblur = async () => { const v = in_().value; if (v) { const c = await call('catalog', `/classify?name=${encodeURIComponent(v)}`); ic.value = c.category; } };
    af.onclick = async () => { await call('packing', `/trips/${id}/autofill`, { method: 'POST' }); renderTrip(id, filter); };
    pa.onclick = async () => { await call('packing', `/trips/${id}/pack-all`, { method: 'POST' }); renderTrip(id, filter); };
    renderMore(t, filter);
  }
  cp.onclick = async () => { const title = prompt('Назва нової поїздки', t.title + ' (копія)'); if (title) { const n = await call('packing', `/trips/${id}/copy`, { method: 'POST', body: { title, only_used: confirm('Копіювати лише речі, що знадобились?') } }); renderTrip(n.id); } };
  tpl.onclick = async () => { await call('packing', `/trips/${id}/save-as-template`, { method: 'POST' }); show('templates'); };
  renderWeather(t, filter);
  sb.onclick = async () => { try { const r = await call('packing', `/trips/${id}/shares`, { method: 'POST', body: { username: su.value, can_edit: se.checked } }); sm.textContent = `Доступ надано: ${r.username}`; } catch (e) { sm.textContent = e.message; } };
}

// ---------- «Ще можна взяти»: розширені рекомендації catalog-service ----------
async function renderMore(t, filter) {
  const box = document.getElementById('more'); if (!box) return;
  let rec;
  try { rec = await call('catalog', `/recommendations?trip_type=${t.trip_type}&days=${tripDays(t)}`); }
  catch (e) { box.innerHTML = `<h3>Ще можна взяти</h3><p class="muted">${esc(e.message)}</p>`; return; }
  const have = new Set(t.items.map(i => i.name.toLowerCase()));
  const left = rec.items.filter(i => !have.has(i.name.toLowerCase()));
  if (!left.length) { box.innerHTML = '<h3>Ще можна взяти</h3><p class="muted">Усі запропоновані речі вже у списку 👍</p>'; return; }
  const groups = {}; left.forEach(i => (groups[i.category] = groups[i.category] || []).push(i));
  box.innerHTML = `<h3>Ще можна взяти <span class="muted">${left.length} підказок для типу «${TYPES[t.trip_type]}»</span></h3>
    ${Object.keys(CAT).filter(c => groups[c]).map(c => `<div class="more-row"><div class="more-cat">${CAT[c]}</div><div class="chips">${groups[c].map(i =>
      `<button class="chip ${i.essential ? 'ess' : ''}" data-add="${esc(i.name)}" data-cat="${i.category}" data-q="${i.quantity}" title="${i.essential ? 'рекомендовано для цього типу поїздки' : 'за бажанням'}">+ ${esc(i.name)}${i.quantity > 1 ? ' ×' + i.quantity : ''}</button>`).join('')}</div></div>`).join('')}`;
  box.querySelectorAll('[data-add]').forEach(b => b.onclick = async () => {
    b.disabled = true;
    await call('packing', `/trips/${t.id}/items`, { method: 'POST', body: { name: b.dataset.add, category: b.dataset.cat, quantity: +b.dataset.q } });
    renderTrip(t.id, filter);
  });
}
const in_ = () => document.getElementById('in');

// ---------- погода (weather-service) ----------
const WD = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
const fmtDay = s => { const d = new Date(s + 'T00:00'); return `${WD[d.getDay()]}, ${String(d.getDate()).padStart(2, '0')}.${String(d.getMonth() + 1).padStart(2, '0')}`; };
const deg = v => v == null ? '–' : `${Math.round(v)}°`;
async function renderWeather(t, filter) {
  const box = document.getElementById('wx'); if (!box) return;
  const cityForm = (val = '') => t.can_edit ? `<div class="row"><input id="wc" placeholder="Місто" value="${esc(val)}"><button class="link" id="wcs">оновити місто</button></div>` : '';
  const bindCity = () => { const b = document.getElementById('wcs'); if (b) b.onclick = async () => {
    await call('packing', `/trips/${t.id}`, { method: 'PATCH', body: { destination: document.getElementById('wc').value } }); renderTrip(t.id, filter); }; };
  if (!t.destination) { box.innerHTML = `<h3>🌤️ Погода</h3><p class="muted">Вкажіть місто поїздки, щоб побачити прогноз.</p>${cityForm()}`; bindCity(); return; }
  const p = new URLSearchParams({ city: t.destination });
  if (t.start_date) p.set('start', t.start_date); if (t.end_date) p.set('end', t.end_date);
  let w;
  try { w = await call('weather', '/forecast?' + p); }
  catch (e) { box.innerHTML = `<h3>🌤️ Погода</h3><p class="muted">${esc(e.message)}</p>${cityForm(t.destination)}`; bindCity(); return; }
  const have = new Set(t.items.map(i => i.name.toLowerCase()));
  const hints = w.hints.filter(h => !have.has(h.name.toLowerCase()));
  box.innerHTML = `<div class="row" style="justify-content:space-between"><h3 style="margin:0">🌤️ Погода: ${esc(w.place.name)}${w.place.country ? ', ' + esc(w.place.country) : ''}</h3>
      <span class="muted">джерело: <a href="https://open-meteo.com/" target="_blank" rel="noopener">${esc(w.source)}</a></span></div>
    ${w.message ? `<p class="muted">${esc(w.message)}</p>` : ''}
    ${w.climate_note ? `<p class="wx-note">ℹ️ ${esc(w.climate_note)}</p>` : ''}
    ${w.days.length ? `<div class="wx-days">${w.days.map(d => `<div class="wx-day ${d.kind === 'climate' ? 'climate' : ''}"><div class="muted">${fmtDay(d.date)}</div>${d.kind === 'climate' ? '<div class="wx-badge">орієнтовно</div>' : ''}
      <div class="wx-ico" title="${esc(d.description)}">${d.icon}</div><div><b>${deg(d.t_max)}</b> <span class="muted">${deg(d.t_min)}</span></div>
      <div class="muted">${esc(d.description)}</div><div class="muted">💧 ${d.precipitation_probability ?? '–'}% · 💨 ${d.wind_kmh == null ? '–' : Math.round(d.wind_kmh)} км/год</div></div>`).join('')}</div>` : ''}
    ${hints.length ? `<h4 style="margin:14px 0 6px">Варто взяти з огляду на погоду</h4>${hints.map((h, i) => `<div class="row"><span>${esc(h.name)}</span><span class="muted">— ${esc(h.reason)}</span>
      ${t.can_edit ? `<button class="link" data-hint="${i}">+ додати</button>` : ''}</div>`).join('')}` : ''}
    ${cityForm(t.destination)}`;
  bindCity();
  box.querySelectorAll('[data-hint]').forEach(el => el.onclick = async () => {
    const h = hints[+el.dataset.hint];
    await call('packing', `/trips/${t.id}/items`, { method: 'POST', body: { name: h.name, category: h.category, quantity: 1 } }); renderTrip(t.id, filter); });
}

// ---------- каталог (catalog-service) ----------
async function renderCatalog() {
  app.innerHTML = `<div class="card"><h2>Каталог речей</h2><div class="row">
    <select id="cc"><option value="">усі категорії</option>${opts(CAT)}</select>
    <select id="ct"><option value="">усі типи поїздок</option>${opts(TYPES)}</select><input id="cq" placeholder="пошук"></div><div id="cl"></div></div>`;
  const load = async () => {
    const p = new URLSearchParams(); if (cc.value) p.set('category', cc.value); if (ct.value) p.set('trip_type', ct.value); if (cq.value) p.set('q', cq.value);
    const items = await call('catalog', '/items?' + p);
    cl.innerHTML = `<table><tr><th>Річ</th><th>Категорія</th><th>Типи поїздок</th></tr>${items.map(i => `<tr><td>${esc(i.name)}</td><td>${CAT[i.category]}</td>
      <td>${i.trip_types.map(x => `<span class="tag">${TYPES[x]}</span>`).join(' ')}</td></tr>`).join('')}</table>`;
  };
  cc.onchange = ct.onchange = load; cq.oninput = load; load();
}

// ---------- аналітика (analytics-service) ----------
async function renderAnalytics() {
  const r = await call('analytics', '/report/me');
  const list = obj => Object.entries(obj).map(([k, v]) => `<tr><td>${CAT[k] || TYPES[k] || k}</td><td>${v}</td></tr>`).join('') || '<tr><td class="muted">немає даних</td></tr>';
  app.innerHTML = `<div class="grid">
    <div class="card"><div class="muted">Поїздок</div><h2>${r.trips_created}</h2></div>
    <div class="card"><div class="muted">Повністю спаковано</div><h2>${r.fully_packed_trips}</h2></div></div>
    <div class="grid"><div class="card"><h3>Поїздки за типами</h3><table>${list(r.trips_by_type)}</table></div>
    <div class="card"><h3>Речі за категоріями</h3><table>${list(r.items_added_by_category)}</table></div></div>
    <div class="card"><h3>Як оптимізувати список</h3>${r.optimization_tips.map(t => `<p>💡 ${esc(t)}</p>`).join('') || '<p class="muted">Позначайте після поїздки, які речі знадобились, — тут з’являться поради.</p>'}</div>`;
}

// ---------- профіль (auth-service) ----------
async function renderProfile() {
  me = await call('auth', '/me');
  app.innerHTML = `<div class="card"><h2>Профіль</h2><p class="muted">${esc(me.email)} · ${esc(me.username)} · роль: ${me.role}</p>
    <div class="row"><input id="pn" value="${esc(me.full_name)}" placeholder="Ім'я"><input id="pc" value="${esc(me.home_city)}" placeholder="Місто">
    <button class="primary" id="ps">Зберегти</button></div></div><div id="adm"></div>`;
  ps.onclick = async () => { await call('auth', '/me', { method: 'PATCH', body: { full_name: pn.value, home_city: pc.value } }); start(); };
  if (me.role === 'admin') {
    const users = await call('auth', '/admin/users');
    adm.innerHTML = `<div class="card"><h3>Користувачі (адміністрування)</h3><table><tr><th>Логін</th><th>Email</th><th>Роль</th><th>Активний</th></tr>
      ${users.map(u => `<tr><td>${esc(u.username)}</td><td>${esc(u.email)}</td><td>${u.role}</td><td>${u.is_active ? 'так' : 'ні'}</td></tr>`).join('')}</table></div>`;
  }
}

tokens ? start().catch(() => renderLogin()) : renderLogin();
