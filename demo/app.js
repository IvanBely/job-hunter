'use strict';
const jobs = JSON.parse(document.getElementById('fixtures').textContent)
  .sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
const config = JSON.parse(document.getElementById('dashboard-config').textContent);
const statusNames = config.statuses;
const demo = config.mode === 'demo';
const live = config.mode === 'live';
const pageSize = 25;
const storageKey = 'job-hunter.demo.marketing.status.v1';
const byId = id => document.getElementById(id);
const cards = byId('cards');
const detail = byId('detail');
const board = byId('board');
const back = byId('back');
const query = byId('query');
const mode = byId('mode');
const filterStatus = byId('filter-status');
const smallScreen = window.matchMedia('(max-width: 670px)');
const priorityFilter = byId('priority');
const pending = new Set();
let limit = pageSize;
let selected = jobs[0]?.id ?? null;
let kind = '';
let statuses = loadStatuses();
let notificationTimer;

for (const input of document.querySelectorAll('input[name="theme"]')) {
  input.checked = input.value === document.documentElement.dataset.theme;
  input.addEventListener('change', () => {
    document.documentElement.dataset.theme = input.value;
    try { localStorage.setItem(themeKey, input.value); } catch { /* Session only. */ }
    if (requestedTheme !== null && location.protocol.startsWith('http')) {
      const url = new URL(location.href);
      url.searchParams.set('theme', input.value);
      history.replaceState(history.state, '', url);
    }
  });
}

function loadStatuses() {
  const initial = Object.fromEntries(jobs.map(job => [job.id, job.status]));
  if (!demo) return initial;
  try {
    localStorage.removeItem('job-hunter.demo.status.v1');
    const previous = JSON.parse(localStorage.getItem(storageKey) || 'null');
    for (const job of jobs) {
      const status = previous?.[job.id] === 'saved' ? 'review' : previous?.[job.id];
      if (Object.hasOwn(statusNames, status)) initial[job.id] = status;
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

function statusMatches(job) {
  const value = statuses[job.id];
  if (filterStatus.value === 'active') return !['archived', 'rejected'].includes(value) && !job.screenedOut;
  return !filterStatus.value || value === filterStatus.value;
}

function visibleJobs() {
  const search = normalize(query.value.trim()).replace(/\s+/g, ' ');
  const terms = search.split(' ').filter(Boolean);
  const exactCompany = jobs.some(job => normalize(job.company) === search);
  return jobs.filter(job => {
    const searchable = normalize([job.title, job.company, ...job.stack, job.description, job.source, job.analysis, job.location, ...job.tasks].join(' '));
    return (!kind || job.kind === kind) && (!mode.value || job.mode === mode.value)
      && statusMatches(job) && (!priorityFilter?.value || job.priority === priorityFilter.value)
      && (exactCompany ? normalize(job.company) === search : terms.every(term => searchable.includes(term)));
  });
}

function listView() { board.classList.remove('show-details'); back.hidden = true; }

function clearFilters() {
  query.value = ''; mode.value = ''; filterStatus.value = demo ? '' : 'active'; kind = ''; limit = pageSize;
  if (priorityFilter) priorityFilter.value = '';
  listView(); render();
}

if (!demo) filterStatus.add(new Option('Активные в трекере', 'active'));
filterStatus.add(new Option('Все статусы', ''));
for (const [value, label] of Object.entries(statusNames)) filterStatus.add(new Option(label, value));
const kinds = [['', 'Все'], ['Вакансия', 'Вакансии'], ['Проект', 'Проекты']];
if (jobs.some(job => job.kind === 'Уточнить')) kinds.push(['Уточнить', 'Уточнить']);
for (const [value, label] of kinds) {
  const button = makeButton('tab', label);
  button.dataset.kind = value;
  button.append(element('span', '', value ? jobs.filter(job => job.kind === value).length : jobs.length));
  button.addEventListener('click', () => { kind = value; limit = pageSize; listView(); render(); });
  byId('kinds').append(button);
}

function buildCard(job) {
  const card = makeButton('job', '');
  card.dataset.id = job.id;
  card.setAttribute('aria-controls', 'detail');
  card.setAttribute('aria-current', String(job.id === selected));
  const badge = element('span', 'monogram tone-' + job.color, job.initials);
  badge.setAttribute('aria-hidden', 'true');
  const score = element('span', 'score', Number.isFinite(job.score) ? job.score + ' / 100' : (job.priority ?? ''));
  score.setAttribute('aria-label', Number.isFinite(job.score)
    ? 'Рейтинг ' + job.score + ' из 100' : 'Приоритет ' + (job.priority ?? 'не указан'));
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
  if (!Number.isFinite(job.score)) {
    const priority = job.priority ? 'Приоритет ' + job.priority + '. ' : '';
    return element('p', 'match-summary', priority + 'Рейтинг не рассчитан.');
  }
  if (!job.score_breakdown.length) {
    return element('p', 'match-summary', job.score + ' / 100 · Оценка сохранена без расшифровки.');
  }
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
  const matches = job.matches.length ? 'Совпадения по навыкам: ' + job.matches.join(', ') + '.' : 'Совпадений по навыкам нет.';
  rating.append(summary);
  if (job.scoreReconstructed) {
    rating.append(element('p', 'match-summary', 'Расчёт по текущему профилю на дату проверки объявления. Оценка и навыки совпали с сохранёнными.'));
  }
  rating.append(factors);
  // When the card lists a stack, matching skills are highlighted there instead of repeated here.
  if (!job.stack.length) rating.append(element('p', 'match-summary', matches));
  return rating;
}

function renderDetail(job) {
  detail.hidden = false;
  const cover = element('div', 'cover');
  cover.setAttribute('aria-hidden', 'true');
  cover.append(byId('landscape').content.cloneNode(true));
  const hero = element('div', 'd-hero');
  const top = element('div', 'd-top');
  const badge = element('span', 'monogram', job.initials);
  badge.setAttribute('aria-hidden', 'true');
  top.append(badge, element('span', 'd-company', job.company), element('span', 'd-kind', [job.engagement || job.kind, job.posted].filter(Boolean).join(' · ')));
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
  if (job.description) {
    const about = makeSection(job.kind === 'Проект' ? 'О проекте' : 'О вакансии');
    about.append(element('p', '', job.description));
    body.append(about);
  }
  if (job.stack.length) {
    const stack = makeSection('Навыки');
    const tags = element('ul', 'tags');
    const matched = job.matches.map((skill) => skill.toLowerCase());
    for (const tech of job.stack) {
      const tag = element('li', '', tech);
      if (matched.some((skill) => tech.toLowerCase().startsWith(skill))) {
        tag.classList.add('match');
        tag.title = 'Совпадает с профилем';
      }
      tags.append(tag);
    }
    stack.append(tags);
    if (tags.querySelector('.match')) stack.append(element('p', 'match-summary', 'Выделенное совпадает с профилем.'));
    body.append(stack);
  }
  if (job.tasks.length) {
    const responsibilities = makeSection('Задачи');
    const tasks = element('ul', 'tasks');
    for (const task of job.tasks) tasks.append(element('li', '', task));
    responsibilities.append(tasks); body.append(responsibilities);
  }
  for (const [heading, text] of [['Соответствие профилю', job.analysis], ['Следующий шаг', job.nextAction]]) {
    if (text) {
      const section = makeSection(heading);
      section.append(element('p', '', text)); body.append(section);
    }
  }
  if (job.letter) {
    const draft = element('details', 'draft');
    const letter = element('p', 'draft-text', job.letter);
    const copy = makeButton('text-action copy', 'Скопировать');
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(job.letter);
        notify('Черновик скопирован.');
      } catch {
        const range = document.createRange();
        range.selectNodeContents(letter);
        const selection = window.getSelection();
        selection.removeAllRanges(); selection.addRange(range);
        notify('Текст выделен для копирования.');
      }
    });
    draft.append(element('summary', '', 'Черновик отклика'), letter, copy);
    body.append(draft);
  }
  if (config.mode === 'snapshot') {
    body.append(element('p', 'source', 'Статус · ' + statusNames[statuses[job.id]]));
  } else {
    body.append(buildStatus(job));
  }
  const sources = element('div', 'source');
  sources.append(element('p', '', (demo ? 'Пример источника · ' : '') + job.source));
  if (job.checked) sources.append(element('p', '', 'Проверено · ' + job.checked));
  if (job.unverified) sources.append(element('p', '', 'Актуальность объявления нужно проверить.'));
  if (job.origins?.length) {
    const links = element('div', 'source-links');
    for (const origin of job.origins) {
      const link = element('a', '', origin.label);
      link.href = origin.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
      links.append(link);
    }
    sources.append(links);
  }
  body.append(sources);
  detail.replaceChildren(cover, hero, body); detail.setAttribute('aria-labelledby', title.id);
}

function buildStatus(job) {
  const fieldset = element('fieldset', 'status-form');
  fieldset.disabled = pending.has(job.id);
  fieldset.append(element('legend', 'status-legend', 'Статус в трекере'));
  const pills = element('div', 'status-pills');
  for (const [value, label] of Object.entries(statusNames)) {
    const choice = element('label');
    const radio = element('input');
    radio.type = 'radio'; radio.name = 'job-status'; radio.value = value;
    radio.checked = statuses[job.id] === value;
    radio.addEventListener('change', async () => {
      pending.add(job.id); fieldset.disabled = true;
      try {
        if (live) await saveLocalStatus(job.id, value);
        statuses[job.id] = value;
        if (demo) storeStatuses();
        job.screenedOut = false;
        if (!statusMatches(job)) {
          listView(); render(); byId('count').focus();
        } else {
          const card = Array.from(cards.querySelectorAll('.job')).find(entry => entry.dataset.id === job.id);
          if (card) card.replaceWith(buildCard(job));
        }
        notify('Статус обновлён: ' + label.toLocaleLowerCase('ru') + '.');
      } catch {
        notify('Статус не сохранён. Попробуйте ещё раз.');
      } finally {
        pending.delete(job.id);
        if (selected === job.id) {
          const current = detail.querySelector('.status-form');
          if (current) {
            current.disabled = false;
            for (const input of current.querySelectorAll('input')) input.checked = input.value === statuses[job.id];
          }
        }
      }
    });
    choice.append(radio, element('span', '', label)); pills.append(choice);
  }
  fieldset.append(pills);
  return fieldset;
}

function render() {
  const result = visibleJobs();
  if (!result.some(job => job.id === selected)) selected = result.length ? result[0].id : null;
  byId('count').textContent = 'Найдено: ' + result.length;
  for (const tab of byId('kinds').children) tab.setAttribute('aria-pressed', String(tab.dataset.kind === kind));
  cards.replaceChildren(...result.slice(0, limit).map(buildCard));
  if (result.length > limit) {
    const more = makeButton('text-action', 'Показать ещё ' + Math.min(pageSize, result.length - limit));
    more.addEventListener('click', () => {
      const firstAdded = limit;
      limit += pageSize; render();
      cards.querySelectorAll('.job')[firstAdded]?.focus();
    });
    cards.append(more);
  }
  byId('empty-detail').hidden = Boolean(selected);
  if (selected) {
    renderDetail(result.find(job => job.id === selected));
  } else {
    listView(); detail.hidden = true; detail.replaceChildren();
    const empty = element('div', 'empty');
    const button = makeButton('text-action', 'Сбросить фильтры');
    button.addEventListener('click', () => { clearFilters(); query.focus(); });
    if (jobs.length) {
      empty.append(element('h3', '', 'Совпадений нет'), element('p', '', 'Попробуйте другой запрос или измените фильтры.'), button);
    } else {
      empty.append(element('h3', '', 'Пока нет предложений'), element('p', '', live
        ? 'Добавьте ссылки HeadHunter или дождитесь первого сбора.' : 'В этой подборке ещё нет вакансий.'));
    }
    cards.append(empty);
  }
}

back.addEventListener('click', () => {
  listView();
  const last = cards.querySelector('[aria-current=true]');
  if (last) last.focus();
});
query.addEventListener('input', () => { limit = pageSize; listView(); render(); });
for (const select of [mode, filterStatus, priorityFilter]) {
  select?.addEventListener('change', () => { limit = pageSize; listView(); render(); });
}
byId('reset')?.addEventListener('click', () => {
  statuses = Object.fromEntries(jobs.map(job => [job.id, job.status])); storeStatuses();
  selected = jobs[0]?.id ?? null; clearFilters(); notify('Исходные примеры восстановлены.');
});
render();
