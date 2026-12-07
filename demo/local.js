'use strict';

async function saveLocalStatus(url, status) {
  const response = await fetch('/status', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, status }),
  });
  if (!response.ok) throw new Error('Не удалось сохранить статус.');
}

document.getElementById('hh-import').addEventListener('submit', async event => {
  event.preventDefault();
  const links = document.getElementById('hh-links');
  const attachment = document.getElementById('hh-email');
  const status = document.getElementById('hh-import-status');
  const reload = document.getElementById('hh-refresh');
  const button = event.currentTarget.querySelector('button[type=submit]');
  const file = attachment.files[0];
  const content = links.value.trim();
  if ((!file && !content) || (file && content)) {
    status.textContent = 'Для одного импорта выберите письмо или вставьте ссылки.';
    return;
  }
  button.disabled = true;
  status.textContent = 'Читаю вакансии…';
  try {
    const response = await fetch('/import/hh', {
      method: 'POST',
      headers: { 'Content-Type': file ? 'message/rfc822' : 'text/plain' },
      body: file || content,
    });
    if (!response.ok) {
      status.textContent = await response.text() || 'Импорт не удался.';
      return;
    }
    const result = await response.json();
    status.textContent = `Добавлено ${result.new}, обновлено ${result.updated}, уже в подборке ${result.existing}.`;
    reload.hidden = false;
    links.value = '';
    attachment.value = '';
  } catch {
    status.textContent = 'Панель не смогла прочитать письмо или ссылки.';
  } finally {
    button.disabled = false;
  }
});
