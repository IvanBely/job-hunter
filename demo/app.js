'use strict';
const jobs = JSON.parse(document.getElementById('fixtures').textContent).sort((a, b) => b.score - a.score);
const statusNames = { new: 'Новое', saved: 'На рассмотрении', applied: 'Отклик отправлен' };
const storageKey = 'job-hunter.demo.status.v1';
const byId = id => document.getElementById(id);
const cards = byId('cards');
const detail = byId('detail');
const board = byId('board');
const back = byId('back');
const query = byId('query');
const mode = byId('mode');
const filterStatus = byId('filter-status');
const smallScreen = window.matchMedia('(max-width: 670px)');
let selected = jobs[0].id;
let kind = '';
let statuses = loadStatuses();
let notificationTimer;

function loadStatuses() {
  const initial = Object.fromEntries(jobs.map(job => [job.id, job.status]));
  try {
    const previous = JSON.parse(localStorage.getItem(storageKey) || 'null');
    for (const job of jobs) {
      if (previous && Object.hasOwn(statusNames, previous[job.id])) initial[job.id] = previous[job.id];
    }
  } catch { /* The demo also works when storage is disabled. */ }
  return initial;
}

function storeStatuses() {
  try { localStorage.setItem(storageKey, JSON.stringify(statuses)); } catch { /* Keep this session usable. */ }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function makeButton(className, text) {
  const button = element('button', className, text);
  button.type = 'button';
  return button;
}

function notify(text) {
  clearTimeout(notificationTimer);
  byId('notice').textContent = text;
  notificationTimer = setTimeout(() => { byId('notice').textContent = ''; }, 3000);
}

function normalize(text) { return text.toLocaleLowerCase('ru').replaceAll('ё', 'е'); }

function visibleJobs() {
  const search = normalize(query.value.trim()).replace(/\s+/g, ' ');
  const terms = search.split(' ').filter(Boolean);
  const exactCompany = jobs.some(job => normalize(job.company) === search);
  return jobs.filter(job => {
    const searchable = normalize([job.title, job.company, ...job.stack].join(' '));
    return (!kind || job.kind === kind) && (!mode.value || job.mode === mode.value)
      && (!filterStatus.value || statuses[job.id] === filterStatus.value)
      && (exactCompany ? normalize(job.company) === search : terms.every(term => searchable.includes(term)));
  });
}

function listView() { board.classList.remove('show-details'); back.hidden = true; }

function clearFilters() {
  query.value = ''; mode.value = ''; filterStatus.value = ''; kind = '';
  listView(); render();
}

for (const [value, label] of [['', 'Все'], ['Вакансия', 'Вакансии'], ['Проект', 'Проекты']]) {
  const button = makeButton('tab', label);
  button.dataset.kind = value;
  button.append(element('span', '', value ? jobs.filter(job => job.kind === value).length : jobs.length));
  button.addEventListener('click', () => { kind = value; listView(); render(); });
  byId('kinds').append(button);
}

function buildCard(job) {
  const card = makeButton('job', '');
  card.dataset.id = job.id;
  card.setAttribute('aria-controls', 'detail');
  card.setAttribute('aria-current', String(job.id === selected));
  const badge = element('span', 'monogram tone-' + job.color, job.initials);
  badge.setAttribute('aria-hidden', 'true');
  const score = element('span', 'score', String(job.score) + ' / 100');
  score.setAttribute('aria-label', 'Демонстрационный рейтинг ' + job.score + ' из 100');
  score.title = 'Демонстрационный рейтинг для профиля Java/Kotlin';
  const company = element('span', 'company', job.company);
  const meta = element('span', 'job-meta', job.kind + ' · ' + job.mode);
  if (statuses[job.id] !== 'new') meta.append(element('span', 'state', ' · ' + statusNames[statuses[job.id]]));
  card.append(badge, company, score, element('span', 'job-title', job.title), meta);
  card.addEventListener('click', () => {
    selected = job.id;
    board.classList.add('show-details'); back.hidden = false;
    for (const entry of cards.querySelectorAll('.job')) entry.setAttribute('aria-current', String(entry.dataset.id === selected));
    renderDetail(job);
    byId('detail-title').focus({ preventScroll: true });
    if (smallScreen.matches) back.scrollIntoView({ block: 'start' });
  });
  return card;
}

function makeSection(title) {
  const section = element('section', 'section');
  section.append(element('h3', '', title));
  return section;
}

function buildRating(job) {
  const rating = element('details', 'rank-info');
  const summary = element('summary', 'rank-toggle');
  const meter = element('span', 'rating-meter');
  meter.setAttribute('aria-hidden', 'true');
  const fill = element('i');
  fill.style.width = job.score + '%';
  meter.append(fill);
  summary.append(meter, element('b', '', job.score + ' / 100'), element('span', '', 'Как рассчитан рейтинг'));
  const factors = element('dl', 'breakdown');
  for (const factor of job.score_breakdown) {
    const row = element('div');
    const sign = factor.points > 0 ? '+' : '';
    row.append(element('dt', '', factor.label), element('dd', '', sign + factor.points));
    factors.append(row);
  }
  const matches = job.matches.length ? 'Совпадения по стеку: ' + job.matches.join(', ') + '.' : 'Совпадений по стеку нет.';
  rating.append(summary, factors, element('p', 'match-summary', matches));
  return rating;
}

function renderDetail(job) {
  detail.hidden = false;
  const cover = element('div', 'cover');
  cover.setAttribute('aria-hidden', 'true');
  cover.append(element('i', 'fold'));
  const hero = element('div', 'd-hero');
  const top = element('div', 'd-top');
  const badge = element('span', 'monogram', job.initials);
  badge.setAttribute('aria-hidden', 'true');
  top.append(badge, element('span', 'd-company', job.company), element('span', 'd-kind', job.kind + ' · ' + job.posted));
  const title = element('h2', 'd-title', job.title);
  title.id = 'detail-title';
  title.tabIndex = -1;
  const facts = element('dl', 'facts');
  for (const [label, value] of [['Оплата', job.salary], ['Формат', job.mode], ['Локация', job.location]]) {
    const fact = element('div');
    fact.append(element('dt', '', label), element('dd', '', value));
    facts.append(fact);
  }
  hero.append(top, title, buildRating(job), facts);

  const body = element('div', 'd-body');
  const status = element('fieldset', 'status-form');
  status.append(element('legend', 'status-legend', 'Статус в трекере'));
  const pills = element('div', 'status-pills');
  for (const [value, label] of Object.entries(statusNames)) {
    const choice = element('label');
    const radio = element('input');
    radio.type = 'radio'; radio.name = 'job-status'; radio.value = value; radio.checked = statuses[job.id] === value;
    radio.addEventListener('change', () => {
      statuses[job.id] = value; storeStatuses();
      if (filterStatus.value && filterStatus.value !== value) {
        listView(); render(); byId('count').focus();
      } else {
        const card = cards.querySelector('[data-id="' + job.id + '"]');
        if (card) card.replaceWith(buildCard(job));
      }
      notify('Статус обновлён: ' + label.toLocaleLowerCase('ru') + '.');
    });
    choice.append(radio, element('span', '', label)); pills.append(choice);
  }
  status.append(pills);
  const about = makeSection(job.kind === 'Проект' ? 'О проекте' : 'О вакансии');
  about.append(element('p', '', job.description));
  const stack = makeSection('Стек');
  const tags = element('ul', 'tags'); for (const tech of job.stack) tags.append(element('li', '', tech)); stack.append(tags);
  const responsibilities = makeSection('Задачи');
  const tasks = element('ul', 'tasks'); for (const task of job.tasks) tasks.append(element('li', '', task)); responsibilities.append(tasks);
  const draft = element('details', 'draft');
  draft.append(element('summary', '', 'Черновик отклика'), element('p', 'draft-text', job.letter));
  body.append(about, stack, responsibilities, draft, status, element('p', 'source', 'Пример источника · ' + job.source));
  detail.replaceChildren(cover, hero, body); detail.setAttribute('aria-labelledby', title.id);
}

function render() {
  const result = visibleJobs();
  if (!result.some(job => job.id === selected)) selected = result.length ? result[0].id : null;
  byId('count').textContent = 'Найдено: ' + result.length;
  for (const tab of byId('kinds').children) tab.setAttribute('aria-pressed', String(tab.dataset.kind === kind));
  cards.replaceChildren(...result.map(buildCard));
  byId('empty-detail').hidden = Boolean(selected);
  if (selected) {
    renderDetail(result.find(job => job.id === selected));
  } else {
    listView(); detail.hidden = true; detail.replaceChildren();
    const empty = element('div', 'empty');
    const button = makeButton('text-action', 'Сбросить фильтры');
    button.addEventListener('click', () => { clearFilters(); query.focus(); });
    empty.append(element('h3', '', 'Совпадений нет'), element('p', '', 'Попробуйте другой запрос или измените фильтры.'), button);
    cards.append(empty);
  }
}

back.addEventListener('click', () => {
  listView();
  const last = cards.querySelector('[aria-current=true]');
  if (last) last.focus();
});
query.addEventListener('input', () => { listView(); render(); });
for (const select of [mode, filterStatus]) select.addEventListener('change', () => { listView(); render(); });
byId('reset').addEventListener('click', () => {
  statuses = Object.fromEntries(jobs.map(job => [job.id, job.status])); storeStatuses();
  selected = jobs[0].id; clearFilters(); notify('Исходные примеры восстановлены.');
});
render();
