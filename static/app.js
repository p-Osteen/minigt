'use strict';

const BRAND_FILES = {
  'MINI GT': 'products_minigt.json',
  'Pop Race': 'products_poprace.json',
  'Tarmac Works': 'products_tarmacworks.json',
  'INNO64': 'products_inno64.json',
  'Trends Hobby': 'products_trendshobby.json'
};
const HOME = 'MINI GT';       // the tab the site opens on
const PAGE_SIZE = 60;
const NEW_FOR_DAYS = 30;
const NONE = '-';             // shown and filtered on when a model has no value

// Filters per brand, in display order
const FACETS = {
  'MINI GT': ['status', 'brand', 'series', 'collection', 'release_year'],
  'Pop Race': ['status', 'make', 'brand', 'series', 'sub_series', 'made_by', 'release_year'],
  'Tarmac Works': ['status', 'brand', 'series', 'release_year', 'scale'],
  'INNO64': ['status', 'brand', 'series', 'sub_series', 'racing_series', 'release_year', 'scale'],
  'Trends Hobby': ['status', 'brand', 'casting', 'series', 'event', 'release_year']
};
const LABELS = {
  brand: ['Car brand', 'All car brands'],
  series: ['Category', 'All categories'],
  sub_series: ['Tuner or line', 'All tuners and lines'],
  collection: ['Collection', 'All collections'],
  release_year: ['Year', 'All years'],
  scale: ['Scale', 'All scales'],
  status: ['Status', 'All statuses'],
  make: ['Region', 'All regions'],
  made_by: ['Made by', 'All partners'],
  racing_series: ['Racing series', 'All racing series'],
  event: ['Event', 'All events'],
  casting: ['Car model', 'All car models']
};

const $ = id => document.getElementById(id);
const catalogs = {};          // { brand: products[] } — brands already downloaded
const byId = new Map();       // uid -> product
const selected = new Set();   // uids
let brand = HOME;
let products = [];            // every model of the open tab
let shown = [];               // after search, filters and sorting
let filters = {};             // { facet: value }
let sort = 'newest';
let rendered = 0;
let open = null;              // model in the detail view

// ── Loading ─────────────────────────────────────────────────────
async function fetchBrand(name) {
  if (!catalogs[name]) {
    // no-cache revalidates, so repeat visits only download a changed catalog
    const res = await fetch(`database/${BRAND_FILES[name]}`, { cache: 'no-cache' });
    if (!res.ok) throw new Error(res.statusText);
    catalogs[name] = (await res.json()).map(prepare);
  }
  return catalogs[name];
}

function prepare(p) {
  p.uid = byId.size + 1;
  p.code = p.code || p.item_number;
  p.photo = 0;
  p.words = searchWords([p.product_name, p.code, p.item_number, p.brand, p.toy_brand, p.event].join(' '));
  byId.set(p.uid, p);
  return p;
}

async function openBrand(name, keepFilters = false) {
  brand = name;
  if (!keepFilters) filters = {};
  selected.clear();
  updateSelection();
  markActiveBrand();
  $('productGrid').innerHTML = '<div class="skeleton"></div>'.repeat(10);
  try {
    const loaded = await fetchBrand(name);
    if (name !== brand) return; // switched tab while this was loading
    products = loaded;
  } catch (e) {
    if (name !== brand) return;
    products = shown = [];
    $('resultCount').textContent = '';
    showMessage('Could not load the catalog', 'Check your connection and reload the page.');
    return;
  }
  refresh();
}

// ── Search ──────────────────────────────────────────────────────
// Accents and punctuation are ignored: "gtr" finds GT-R, "huracan" finds Huracán,
// and T64-003-RE is found with or without its hyphens.
const fold = s => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
const compact = s => s.replace(/[^\p{L}\p{N}]/gu, '');

function searchWords(text) {
  const words = new Set();
  for (const chunk of fold(text).split(/\s+/)) {
    words.add(compact(chunk));
    chunk.split(/[^\p{L}\p{N}]+/u).forEach(w => words.add(w));
  }
  words.delete('');
  return [...words];
}

const matchesSearch = (p, tokens) => tokens.every(t => p.words.some(w => w.includes(t)));

// ── Filtering and sorting ───────────────────────────────────────
const valueOf = (p, key) => (p[key] === null || p[key] === undefined || p[key] === '') ? NONE : String(p[key]);

const matchesFilters = (p, except) =>
  Object.entries(filters).every(([key, value]) => key === except || valueOf(p, key) === value);

const natural = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const yearOf = p => p.release_year || 0;
// MINI GT: regular cars, Kaido House, BBR, sets, then accessories and one-off codes
const MINIGT_LINES = [/^MGT0[0-5]/, /^KHMG/, /^MGT(6|06)/, /^MGTS/];
const lineRank = p => {
  if (p.toy_brand !== 'MINI GT') return 0;
  const i = MINIGT_LINES.findIndex(line => line.test(p.item_number));
  return i < 0 ? MINIGT_LINES.length : i;
};
const byCode = (a, b) => lineRank(a) - lineRank(b) || natural.compare(a.item_number, b.item_number);
const byCodeDesc = (a, b) => lineRank(a) - lineRank(b) || natural.compare(b.item_number, a.item_number);
const byAdded = (a, b) => (b.date_added || '').localeCompare(a.date_added || '');
const isPreorder = p => p.status === 'Pre-Order';
const SORTS = {
  // Upcoming models first, then what is out already
  newest: (a, b) => isPreorder(b) - isPreorder(a) || (isPreorder(a) ? byCodeDesc(a, b) : 0) || yearOf(b) - yearOf(a) || byAdded(a, b) || byCodeDesc(a, b),
  oldest: (a, b) => (yearOf(a) || 9999) - (yearOf(b) || 9999) || byCode(a, b),
  added: (a, b) => byAdded(a, b) || yearOf(b) - yearOf(a) || byCodeDesc(a, b),
  code: byCode,
  'a-z': (a, b) => natural.compare(a.product_name, b.product_name),
  'z-a': (a, b) => natural.compare(b.product_name, a.product_name)
};

function refresh() {
  const query = $('searchInput').value.trim();
  $('clearSearch').hidden = !query;
  const tokens = fold(query).split(/\s+/).map(compact).filter(Boolean);
  const found = products.filter(p => matchesSearch(p, tokens));
  shown = found.filter(p => matchesFilters(p)).sort(SORTS[sort]);

  renderFilters(found);
  syncUrl(query);
  const total = products.length.toLocaleString();
  $('resultCount').textContent = shown.length === products.length
    ? `${total} models` : `${shown.length.toLocaleString()} of ${total} models`;

  rendered = 0;
  sentinel.disconnect();
  $('productGrid').innerHTML = '';
  if (shown.length) renderBatch();
  else showMessage('No models found', 'Try fewer words, or clear the filters.', true);
}

// Each list only offers values that still give results with the other filters applied
function renderFilters(found) {
  const focused = document.activeElement?.id;
  $('filters').innerHTML = FACETS[brand].map(key => {
    const counts = new Map();
    found.filter(p => matchesFilters(p, key)).forEach(p => {
      const v = valueOf(p, key);
      counts.set(v, (counts.get(v) || 0) + 1);
    });
    if (filters[key] && !counts.has(filters[key])) counts.set(filters[key], 0);
    if (counts.size < 2 && !filters[key]) return '';
    const values = [...counts.keys()].sort((a, b) =>
      (a === NONE) - (b === NONE) || (key === 'release_year' ? b - a : natural.compare(a, b)));
    const options = values.map(v =>
      `<option value="${esc(v)}"${filters[key] === v ? ' selected' : ''}>${esc(v)} (${counts.get(v)})</option>`).join('');
    return `<label class="field">${LABELS[key][0]}
      <select class="select" id="filter-${key}" data-facet="${key}"><option value="">${LABELS[key][1]}</option>${options}</select></label>`;
  }).join('');
  if (focused?.startsWith('filter-')) $(focused)?.focus();

  const n = Object.keys(filters).length;
  $('btnReset').hidden = !n;
  $('filterCount').textContent = n ? ` (${n})` : '';
}

function clearFilters() {
  filters = {};
  refresh();
}

// ── The view lives in the URL so it can be bookmarked or shared ─
const urlKey = facet => facet === 'brand' ? 'car' : facet;

function syncUrl(query) {
  const params = new URLSearchParams();
  if (brand !== HOME) params.set('brand', brand);
  if (query) params.set('q', query);
  if (sort !== 'newest') params.set('sort', sort);
  Object.entries(filters).forEach(([k, v]) => params.set(urlKey(k), v));
  const qs = params.toString();
  history.replaceState(null, '', qs ? `?${qs}` : location.pathname);
}

function restoreFromUrl() {
  const params = new URLSearchParams(location.search);
  if (BRAND_FILES[params.get('brand')]) brand = params.get('brand');
  if (SORTS[params.get('sort')]) sort = params.get('sort');
  FACETS[brand].forEach(key => {
    const v = params.get(urlKey(key));
    if (v) filters[key] = v;
  });
  $('searchInput').value = params.get('q') || '';
  $('sortSelect').value = sort;
}

// ── Cards ───────────────────────────────────────────────────────
function isNew(p) {
  // Back-catalog models that were only just added are not new releases
  if (!p.release_year || p.release_year < new Date().getFullYear()) return false;
  return !!p.date_added && Date.now() - Date.parse(p.date_added) < NEW_FOR_DAYS * 86400000;
}

const isCancelled = p => p.is_cancelled || p.status === 'Cancelled';

// Labels that tell this model apart; "Regular" would be on nearly every card
function tagsOf(p) {
  const tags = [];
  if (isCancelled(p)) tags.push('Cancelled');
  if (p.scale !== '1:64') tags.push(p.scale);
  [p.series, p.sub_series].forEach(t => {
    if (t && !/^(regular|diecast$)/i.test(t)) tags.push(t);
  });
  return [...new Set(tags)];
}

function renderBatch() {
  const slice = shown.slice(rendered, rendered + PAGE_SIZE);
  $('productGrid').insertAdjacentHTML('beforeend', slice.map(cardHtml).join(''));
  rendered += slice.length;
  // Observing anew reports the current position, so batches keep coming until the
  // screen is full, however tall it is
  sentinel.disconnect();
  if (rendered < shown.length) sentinel.observe($('loadSentinel'));
}

const sentinel = new IntersectionObserver(entries => {
  if (entries[0].isIntersecting) renderBatch();
}, { rootMargin: '600px' });

function cardHtml(p) {
  const name = esc(p.product_name);
  return `<article class="card" data-uid="${p.uid}">
    <div class="card-media">
      <button class="card-photo${p.images.length ? '' : ' no-photo'}" type="button" data-act="open" aria-label="Details of ${name}">
        ${p.images.length ? `<img src="${esc(p.images[p.photo])}" alt="" loading="lazy">` : ''}
      </button>
      ${isPreorder(p) ? '<span class="badge preorder">Pre-order</span>' : isNew(p) ? '<span class="badge">New</span>' : ''}
      ${p.images.length > 1 ? `<button class="icon-btn photo-nav prev" type="button" data-act="step" data-step="-1" aria-label="Previous photo of ${name}">‹</button>
        <button class="icon-btn photo-nav next" type="button" data-act="step" data-step="1" aria-label="Next photo of ${name}">›</button>
        <span class="photo-count">${p.photo + 1}/${p.images.length}</span>` : ''}
    </div>
    <div class="card-info">
      <div class="card-top">
        <span class="code">${esc(p.code)}</span>
        <label class="card-check"><input type="checkbox" data-act="select" aria-label="Select ${name} for printing"${selected.has(p.uid) ? ' checked' : ''}></label>
      </div>
      <h3 class="card-name" title="${name}">${name}</h3>
      <p class="card-tags"><span class="year">${p.release_year || NONE}</span>${tagsOf(p).map(t => `<span class="tag">${esc(t)}</span>`).join('')}</p>
    </div>
  </article>`;
}

function showMessage(title, body, canReset = false) {
  $('productGrid').innerHTML = `<div class="empty"><h2>${esc(title)}</h2><p>${esc(body)}</p>
    ${canReset ? '<button class="btn" type="button" data-act="reset">Clear search and filters</button>' : ''}</div>`;
}

function stepPhoto(p, by) {
  p.photo = (p.photo + by + p.images.length) % p.images.length;
  const card = document.querySelector(`.card[data-uid="${p.uid}"]`);
  if (!card) return;
  const photo = card.querySelector('.card-photo');
  photo.classList.remove('no-photo');
  photo.querySelector('img').src = p.images[p.photo];
  card.querySelector('.photo-count').textContent = `${p.photo + 1}/${p.images.length}`;
}

// ── Detail view ─────────────────────────────────────────────────
function openDetail(p) {
  open = p;
  $('detailCode').textContent = p.code;
  $('detailName').textContent = p.product_name;
  const facts = {
    'Model maker': p.toy_brand,
    'Car brand': p.brand !== p.toy_brand && p.brand,
    'Category': p.series,
    'Tuner or line': p.sub_series !== 'Regular' && p.sub_series,
    'Collection': p.collection !== p.series && p.collection,
    'Year': p.release_year || NONE,
    'Scale': p.scale,
    'Status': isCancelled(p) ? 'Cancelled' : p.status,
    'Event': p.event,
    'Edition size': p.limited,
    'Racing series': p.racing_series,
    'Made by': p.made_by
  };
  $('detailFacts').innerHTML = Object.entries(facts).filter(([, v]) => v)
    .map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('');
  $('detailText').textContent = p.description && p.description !== p.product_name ? p.description : '';
  showDetailPhoto();
  $('detail').showModal();
}

function showDetailPhoto() {
  const n = open.images.length;
  const box = document.querySelector('.detail-photo');
  box.classList.toggle('no-photo', !n);
  $('detailImg').src = n ? open.images[open.photo] : 'data:,';
  $('detailImg').alt = n ? `${open.product_name}, photo ${open.photo + 1} of ${n}` : '';
  box.querySelectorAll('.photo-nav').forEach(b => { b.hidden = n < 2; });
  $('detailCount').textContent = n > 1 ? `${open.photo + 1}/${n}` : '';
}

function stepDetail(by) {
  if (!open || open.images.length < 2) return;
  stepPhoto(open, by);
  showDetailPhoto();
}

// ── Selection and printing ──────────────────────────────────────
function updateSelection() {
  $('selectionBar').hidden = !selected.size;
  $('selCount').textContent = `${selected.size} selected`;
}

const printOption = name => new FormData($('printForm')).get(name);
const selectedModels = () => [...selected].map(uid => byId.get(uid));

function printSet() {
  if (printOption('scope') === 'selected') return selectedModels();
  if (printOption('scope') === 'filtered') return shown;
  const car = $('printBrand').value;
  return car ? products.filter(p => p.brand === car) : products;
}

function updatePrintCount() {
  const n = printSet().length;
  $('printBrandField').hidden = printOption('scope') !== 'all';
  $('printCount').textContent = n === 1 ? '1 model' : `${n.toLocaleString()} models`;
  $('btnExport').disabled = !n;
}

function openPrintDialog() {
  const cars = [...new Set(products.map(p => p.brand))].sort(natural.compare);
  $('printBrand').innerHTML = '<option value="">All car brands</option>' + cars.map(c => `<option>${esc(c)}</option>`).join('');
  updatePrintCount();
  $('printDialog').showModal();
}

function exportCatalog(models) {
  // Hand the models over through localStorage: a whole catalog does not fit in a URL
  localStorage.setItem('printCatalog', JSON.stringify({
    brand,
    cols: Number(printOption('cols')),
    products: models.map(p => ({ n: p.code, t: p.product_name, i: p.images[0] || '' }))
  }));
  window.open('catalog_print.html', '_blank');
}

// ── Helpers ─────────────────────────────────────────────────────
const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ESCAPES[c]);

function markActiveBrand() {
  document.querySelectorAll('.brand-tab').forEach(tab => {
    const active = tab.dataset.brand === brand;
    tab.setAttribute('aria-pressed', active);
    if (active) tab.scrollIntoView({ block: 'nearest', inline: 'center' });
  });
  document.title = `${brand} 1:64 Catalog`;
}

function toggleFilters(show) {
  $('filterSidebar').classList.toggle('open', show);
  $('scrim').classList.toggle('show', show);
  $('btnFilters').setAttribute('aria-expanded', show);
  (show ? $('btnCloseFilters') : $('btnFilters')).focus();
}

function onGridClick(e) {
  const act = e.target.closest('[data-act]');
  if (!act) return;
  if (act.dataset.act === 'reset') {
    $('searchInput').value = '';
    clearFilters();
    return;
  }
  const p = byId.get(Number(act.closest('.card').dataset.uid));
  if (act.dataset.act === 'open') openDetail(p);
  if (act.dataset.act === 'step') stepPhoto(p, Number(act.dataset.step));
  if (act.dataset.act === 'select') {
    if (act.checked) selected.add(p.uid);
    else selected.delete(p.uid);
    updateSelection();
  }
}

function onKey(e) {
  if (open) {
    if (e.key === 'ArrowLeft') stepDetail(-1);
    if (e.key === 'ArrowRight') stepDetail(1);
    return;
  }
  if (e.key === 'Escape' && $('filterSidebar').classList.contains('open')) toggleFilters(false);
  if ((e.ctrlKey || e.metaKey) && e.key === 'p') {
    e.preventDefault();
    if (!$('printDialog').open) openPrintDialog();
  }
  if (e.key === '/' && !/INPUT|SELECT/.test(document.activeElement.tagName)) {
    e.preventDefault();
    $('searchInput').focus();
  }
}

document.addEventListener('DOMContentLoaded', () => {
  $('brandTabs').innerHTML = Object.keys(BRAND_FILES)
    .map(b => `<button class="brand-tab" type="button" data-brand="${b}">${b}</button>`).join('');
  restoreFromUrl();
  openBrand(brand, true);

  $('brandTabs').addEventListener('click', e => {
    const name = e.target.dataset.brand;
    if (!name || name === brand) return;
    window.scrollTo(0, 0);
    openBrand(name);
  });

  let typing;
  $('searchInput').addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(refresh, 120);
  });
  $('clearSearch').addEventListener('click', () => {
    $('searchInput').value = '';
    $('searchInput').focus();
    refresh();
  });
  $('sortSelect').addEventListener('change', e => { sort = e.target.value; refresh(); });

  $('filters').addEventListener('change', e => {
    const key = e.target.dataset.facet;
    if (e.target.value) filters[key] = e.target.value;
    else delete filters[key];
    refresh();
  });
  $('btnReset').addEventListener('click', () => {
    clearFilters();
    $('filters').querySelector('select')?.focus();
  });
  $('btnFilters').addEventListener('click', () => toggleFilters(true));
  $('btnCloseFilters').addEventListener('click', () => toggleFilters(false));
  $('scrim').addEventListener('click', () => toggleFilters(false));

  $('productGrid').addEventListener('click', onGridClick);
  // Image errors do not bubble, so listen while the event travels down
  document.addEventListener('error', e => {
    if (e.target.tagName === 'IMG') e.target.parentElement.classList.add('no-photo');
  }, true);

  document.querySelectorAll('dialog').forEach(d => d.addEventListener('click', e => {
    if (e.target === d || e.target.closest('[data-close]')) d.close();
  }));
  $('detail').addEventListener('click', e => {
    const nav = e.target.closest('[data-step]');
    if (nav) stepDetail(Number(nav.dataset.step));
  });
  $('detail').addEventListener('close', () => { open = null; });

  $('btnPrint').addEventListener('click', openPrintDialog);
  $('printForm').addEventListener('change', updatePrintCount);
  $('printForm').addEventListener('submit', () => exportCatalog(printSet()));
  $('btnPrintSel').addEventListener('click', () => exportCatalog(selectedModels()));
  $('btnClearSel').addEventListener('click', () => {
    selected.clear();
    document.querySelectorAll('.card-check input').forEach(box => { box.checked = false; });
    updateSelection();
  });

  document.addEventListener('keydown', onKey);
});
