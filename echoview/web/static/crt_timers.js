for (const editor of document.querySelectorAll('[data-crt-timers]')) {
  const list = editor.querySelector('[data-crt-timer-list]');
  const template = editor.querySelector('[data-crt-timer-template]');
  const add = editor.querySelector('[data-crt-add]');
  const limit = Number(editor.dataset.timerLimit);
  let nextId = list.children.length;

  function refreshRows() {
    add.disabled = list.children.length >= limit;
    for (const [index, row] of Array.from(list.children).entries()) {
      row.querySelector('[data-crt-timer-title]').textContent = `Timer ${index + 1}`;
    }
  }

  add.addEventListener('click', () => {
    if (list.children.length >= limit) return;
    const row = template.content.firstElementChild.cloneNode(true);
    for (const field of row.querySelectorAll('input[name]')) {
      field.name = field.name.replace('__timer__', String(nextId));
    }
    row.querySelector('[data-crt-timer-id]').value = nextId++;
    list.append(row);
    refreshRows();
    row.querySelector('input[type="number"]').focus();
  });

  list.addEventListener('click', event => {
    const remove = event.target.closest('[data-crt-remove]');
    if (!remove) return;
    const row = remove.closest('[data-crt-timer]');
    const neighbor = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    refreshRows();
    (neighbor?.querySelector('[data-crt-remove]') || add).focus();
  });

  refreshRows();
}
