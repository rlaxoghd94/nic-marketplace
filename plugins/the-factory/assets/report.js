const el = id => document.getElementById(id);
const issues = Array.from(document.querySelectorAll('.issue'));
let view = 'all';
function filter() {
  const term = el('query').value.trim().toLowerCase();
  let count = 0;
  for (const row of issues) {
    row.hidden = (view !== 'all' && view !== row.dataset.status)
      || (el('level').value && row.dataset.level !== el('level').value)
      || (el('area').value && row.dataset.area !== el('area').value)
      || !row.textContent.toLowerCase().includes(term);
    if (!row.hidden) count++;
  }
  el('empty').hidden = count !== 0;
  el('shown').textContent = el('shown').dataset.count.replace('{n}', count);
  for (const tab of document.querySelectorAll('[data-view]')) {
    tab.classList.toggle('active', tab.dataset.view === view);
    tab.setAttribute('aria-pressed', tab.dataset.view === view);
  }
}
for (const tab of document.querySelectorAll('[data-view]')) {
  tab.onclick = () => { view = tab.dataset.view; filter(); };
}
for (const control of ['level', 'area', 'query']) el(control).oninput = filter;
for (const button of document.querySelectorAll('[data-target], [data-filter]')) {
  button.onclick = () => {
    view = 'all';
    el('area').value = button.dataset.target || '';
    el('level').value = button.dataset.filter || '';
    el('query').value = '';
    filter();
    el('issues').scrollIntoView();
  };
}
el('theme').onclick = () => {
  const root = document.documentElement;
  root.dataset.theme = getComputedStyle(root).colorScheme === 'dark' ? 'light' : 'dark';
};
el('print').onclick = () => window.print();
let closed = [];
window.onbeforeprint = () => {
  closed = Array.from(document.querySelectorAll('details:not([open])'));
  closed.forEach(row => row.open = true);
};
window.onafterprint = () => closed.forEach(row => row.open = false);
document.querySelector('.state').onclick = () => el('coverage').open = true;
filter();
for (const link of document.querySelectorAll('.jump')) {
  link.onclick = () => {
    view = 'all';
    for (const id of ['area', 'level', 'query']) el(id).value = '';
    filter();
    el(link.hash.slice(1)).open = true;
  };
}
