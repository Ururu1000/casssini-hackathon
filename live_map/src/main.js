import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import './style.css';
import { detectChanges } from './detect.js';
import { currentCatalog, latestProduct, readTrueColor, scanSentinel, today } from './sentinel.js';
import archiveText from '../../docs/ndvi_alerts.geojson?raw';
import parcelsText from '../../docs/dumping_parcels.geojson?raw';
import halsterenCandidates from '../../docs/detector_halsteren_2024.geojson?raw';
import baarleCandidates from '../../docs/detector_baarle_2024.geojson?raw';

const byId = (id) => document.getElementById(id);
const ui = Object.fromEntries(['map', 'fit', 'pick', 'end', 'region', 'run', 'stop', 'historical', 'context',
  'auto', 'detector', 'detector-key', 'latest', 'used', 'checked', 'status', 'progress', 'count', 'empty', 'result-list', 'detail',
  'comparison', 'comparison-status', 'comparison-frames', 'comparison-legend', 'comparison-expand',
  'comparison-modal', 'comparison-modal-close', 'comparison-modal-frames', 'comparison-modal-legend']
  .map((id) => [id, byId(id)]));
const archive = JSON.parse(archiveText);
const parcels = JSON.parse(parcelsText);
const HOME = [4.300, 51.514, 4.320, 51.526];
const regions = {
  halsteren: HOME,
  rijsbergen: [4.679, 51.532, 4.697, 51.543],
  baarle: [4.885, 51.412, 4.935, 51.442],
  hamont: [5.512, 51.267, 5.530, 51.279],
};
const stations = { 'nl-rijsbergen-2020': 'Рейсберген · MDMA в грунтовой воде',
  'nl-baarle-q203-2024': 'Барле‑Нассау · поле Q203', 'nl-baarle-r765-2024': 'Барле‑Нассау · поле R765',
  'nl-baarle-gorpeind-field-2024': 'Барле‑Нассау · Горпейнд' };
const sources = {
  halsteren: 'https://www.omwb.nl/nieuws/sanering-grootste-drugslozingsput-van-het-land-van-start',
  browser: 'https://browser.dataspace.copernicus.eu/',
  detectorReview: 'https://github.com/Ururu1000/casssini-hackathon/blob/127c2e5/docs/detector_review.md',
};
const reviewClasses = new Map([
  ['remediation', { label: 'Санация', color: '#235baf' }],
  ['construction', { label: 'Стройка / земляные работы', color: '#925700' }],
  ['yard', { label: 'Двор / хозяйственная площадка', color: '#693aa6' }],
  ['agriculture', { label: 'Агротехника', color: '#33723b' }],
  ['unexplained', { label: 'Причина неясна · участок для проверки', color: '#d00c51' }],
]);
const unreviewed = { label: 'Оценка по аэрофото не опубликована', color: '#4a616c' };
const labels = {
  no_catalog: 'За последние 42 дня до выбранной даты каталог не вернул снимков.',
  unmatched: 'Снимки есть в CDSE. Для этой области пока нет совпадающих окон GeoTIFF, покрывающих её целиком.',
  clouds: 'В доступных сценах недостаточно пригодных пикселей. Попробуйте другую дату или область.',
  short_baseline: 'Пригодные свежие снимки есть. Для анализа не хватает двух исторических сезонов.',
};

let area = HOME;
let running, probe;
let selecting = false;
let scannedProduct = null;
let selectedSignalLayer = null;
let comparisonData = null;

const leafletBounds = ([west, south, east, north]) => [[south, west], [north, east]];
const map = L.map(ui.map, { scrollWheelZoom: true });
map.createPane('detectorCandidates').style.zIndex = '410';
map.createPane('liveSignals').style.zIndex = '420';
const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxNativeZoom: 19, maxZoom: 20, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).addTo(map);
tiles.on('tileerror', () => ui.map.classList.add('tiles-unavailable'));
map.attributionControl.setPrefix(false);
const boundary = L.rectangle(leafletBounds(area), { color: '#72deff', weight: 2, fillOpacity: 0.025, interactive: false }).addTo(map);

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function appendLink(parent, name, href) {
  const link = element('a', name);
  link.href = href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  parent.append(link);
}

function details(title, rows, text, link, footer) {
  const attributes = document.createElement('dl');
  for (const [label, value] of rows) attributes.append(element('dt', label), element('dd', value));
  ui.detail.replaceChildren(element('h3', title), attributes);
  if (text) ui.detail.append(element('p', text));
  if (footer) {
    const note = element('p', footer);
    note.className = 'review-source';
    ui.detail.append(note);
  }
  if (link) appendLink(ui.detail, ...link);
  delete ui.detail.dataset.layer;
  ui.detail.hidden = false;
}

const historicLayer = L.geoJSON(archive, {
  style: { color: '#d4e5e8', dashArray: '5 4', weight: 2, fillColor: '#aac2cb', fillOpacity: 0.22 },
  onEachFeature(feature, layer) {
    layer.bindTooltip('Халстерен · архивный сигнал');
    layer.on('click', () => {
      const p = feature.properties;
      details('Халстерен · архивный эпизод', [['Первый сигнал', p.first_candidate], ['Повтор', p.confirmed_on],
        ['Падение относительно контроля', formatNDVI(p.max_gap_drop)]],
      'Эпизод из опубликованных результатов проекта связан с документированной вырубкой и выемкой грунта при санации.',
      ['Материалы о санации', sources.halsteren]);
    });
  },
});
const parcelLayer = L.geoJSON(parcels, {
  style: { color: '#879fab', dashArray: '5 4', weight: 2, fillOpacity: 0.08 },
  onEachFeature(feature, layer) {
    const p = feature.properties;
    layer.bindTooltip(stations[p.case_id] ?? p.parcel_id);
    layer.on('click', () => details(stations[p.case_id] ?? p.parcel_id,
      [['Кадастровый участок', p.parcel_id]], 'Архивный контур участка. Фактическая площадь воздействия может быть меньше.',
      ['Геометрия PDOK', p.source_url]));
  },
});
const archiveLayers = L.layerGroup([historicLayer, parcelLayer]).addTo(map);

const formatNDVI = (value) => new Intl.NumberFormat('ru', { maximumFractionDigits: 3 }).format(value);
const formatArea = (value) => `${new Intl.NumberFormat('ru').format(value)} м²`;
const optionalNumber = (value, format) => Number.isFinite(value) ? format(value) : '—';

function candidateStyle({ properties: p }) {
  const { color } = reviewClasses.get(p.review_class) ?? unreviewed;
  const unexplained = p.review_class === 'unexplained';
  const field = p.kind === 'field';
  return {
    color, fillColor: color, weight: unexplained ? 4 : 2,
    dashArray: field ? '7 4' : null,
    fillOpacity: field ? (unexplained ? 0.14 : 0.04) : (unexplained ? 0.55 : 0.22),
    className: 'detector-feature',
  };
}

function showCandidate(region, p) {
  if (selecting) return;
  const review = reviewClasses.get(p.review_class) ?? unreviewed;
  const recovered = p.recovered_next_year === true ? 'Да' : p.recovered_next_year === false ? 'Нет' : 'Нет данных';
  const ndvi = `${optionalNumber(p.ndvi_baseline, formatNDVI)} → ${optionalNumber(p.ndvi_now, formatNDVI)}`;
  details(`${region} · кандидат №${p.rank ?? '—'}`, [
    ['Оценка детектора', optionalNumber(p.score, formatNDVI)],
    ['Площадь', optionalNumber(p.area_m2, formatArea)],
    ['Тип', p.kind === 'field' ? 'Контур поля' : p.kind === 'patch' ? 'Пятно' : '—'],
    ['Местность', p.land ?? '—'], ['NDVI · база и наблюдение', ndvi],
    ['Восстановление в следующем году', recovered], ['Оценка по аэрофото', review.label],
  ], p.review_note, ['Отчёт о проверке по аэрофото', sources.detectorReview],
  p.review_source ?? (review === unreviewed ? null : 'Визуально по аэрофото, без полевой проверки'));
  ui.detail.dataset.layer = 'detector';
  ui.detail.scrollIntoView({ block: 'nearest' });
}

const detectorLayer = L.featureGroup([
  ['Халстерен', halsterenCandidates], ['Барле‑Нассау', baarleCandidates],
].map(([region, raw]) => {
  const { features } = JSON.parse(raw);
  features.sort((a, b) => Number(a.properties.review_class === 'unexplained')
    - Number(b.properties.review_class === 'unexplained'));
  return L.geoJSON(features, {
    pane: 'detectorCandidates',
    style: candidateStyle,
    onEachFeature({ properties: p }, layer) {
      const review = reviewClasses.get(p.review_class) ?? unreviewed;
      const label = `${region} · кандидат №${p.rank ?? '—'} · ${review.label}`;
      layer.bindTooltip(element('span', label));
      layer.on('click', () => showCandidate(region, p));
      layer.on('add', () => {
        const path = layer.getElement();
        path.setAttribute('tabindex', '0');
        path.setAttribute('role', 'button');
        path.setAttribute('aria-label', label);
        path.onkeydown = (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            showCandidate(region, p);
          }
        };
      });
    },
  });
})).addTo(map);
const hasUnexplained = detectorLayer.getLayers().some((group) =>
  group.getLayers().some((layer) => layer.feature.properties.review_class === 'unexplained'));
ui['detector-key'].hidden = !hasUnexplained;

const signalStyle = (active, repeated) => ({
  color: active ? '#fff0b4' : '#ffac50', weight: active ? 3 : 2, dashArray: repeated ? null : '5 4',
  fillColor: '#f88432', fillOpacity: active ? 0.48 : 0.28,
});
const signalsLayer = L.geoJSON(null, {
  pane: 'liveSignals',
  style: ({ properties }) => signalStyle(false, properties.previousDate),
  onEachFeature(feature, layer) { layer.on('click', () => selectSignal(feature, layer)); },
}).addTo(map);

function selectSignal({ properties: p }, layer) {
  selectedSignalLayer = layer;
  signalsLayer.eachLayer((item) => item.setStyle(signalStyle(item === layer, item.feature.properties.previousDate)));
  drawComparisonChanges();
  for (const button of ui['result-list'].querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.rank === String(p.rank)));
  }
  details(`Участок ${p.rank} · изменение растительности`, [
    ['Снимок Sentinel‑2', p.date], ['Повтор на снимке', p.previousDate ?? 'Пока нет'],
    ['Площадь пикселей', formatArea(p.squareMeters)], ['Снижение с учётом фона', formatNDVI(p.drop)],
    ['NDVI на снимке', formatNDVI(p.current)], ['NDVI в прошлые сезоны', formatNDVI(p.baseline)],
  ], `Контур охватывает группу пикселей. Сцена ${p.sceneId}.`, ['Открыть Copernicus Browser', sources.browser]);
  if (!ui.comparison.hidden) {
    const link = element('a', 'Сравнить снимки');
    link.href = '#comparison';
    ui.detail.append(link);
  }
}

function showStatus(message, error = false) {
  ui.status.textContent = message;
  ui.status.dataset.error = String(error);
}

function closeComparisonModal() {
  if (ui['comparison-modal'].open) ui['comparison-modal'].close();
  ui['comparison-modal-frames'].replaceChildren();
  ui['comparison-modal-legend'].hidden = true;
}

function clearResults() {
  selectedSignalLayer = null;
  comparisonData = null;
  closeComparisonModal();
  signalsLayer.clearLayers();
  ui['result-list'].replaceChildren();
  ui.detail.hidden = true;
  ui.comparison.hidden = true;
  ui['comparison-expand'].hidden = true;
  ui['comparison-frames'].replaceChildren();
  ui['comparison-legend'].hidden = true;
  ui.count.textContent = '';
  ui.used.textContent = '—';
  ui.empty.hidden = false;
  ui.empty.textContent = 'Запустите сканирование, чтобы сравнить снимки с тем же периодом прошлых лет.';
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function outlinePath(pixelIndices, width) {
  const group = new Set(pixelIndices);
  const edges = [];
  for (const pixel of group) {
    const x = pixel % width;
    const y = Math.floor(pixel / width);
    if (y === 0 || !group.has(pixel - width)) edges.push(`M${x} ${y}h1`);
    if (!group.has(pixel + width)) edges.push(`M${x} ${y + 1}h1`);
    if (x === 0 || !group.has(pixel - 1)) edges.push(`M${x} ${y}v1`);
    if (x === width - 1 || !group.has(pixel + 1)) edges.push(`M${x + 1} ${y}v1`);
  }
  return edges.join('');
}

function drawComparisonChanges() {
  const wrappers = document.querySelectorAll('.comparison-image[data-has-changes="true"]');
  if (!wrappers.length) return;
  for (const wrapper of wrappers) {
    const overlay = wrapper.querySelector('.comparison-overlay');
    const context = overlay?.getContext('2d');
    if (!context) continue;
    const width = overlay.width;
    const mask = context.createImageData(width, overlay.height);
    const basePaths = [];
    const selectedPaths = [];
    signalsLayer.eachLayer((layer) => {
      const isSelected = layer === selectedSignalLayer;
      const fill = isSelected ? [255, 224, 130, 68] : [255, 148, 40, 44];
      const pixels = layer.feature.properties.pixelIndices;
      for (const pixel of pixels) mask.data.set(fill, pixel * 4);
      const path = outlinePath(pixels, width);
      if (path) (isSelected ? selectedPaths : basePaths).push(path);
    });
    context.putImageData(mask, 0, 0);
    wrapper.querySelector('.comparison-outline-base')?.setAttribute('d', basePaths.join(' '));
    wrapper.querySelector('.comparison-outline-selected')?.setAttribute('d', selectedPaths.join(' '));
  }
  ui['comparison-legend'].hidden = false;
  if (ui['comparison-modal'].open) ui['comparison-modal-legend'].hidden = false;
}

function comparisonFrame(label, date, pixels, { width, height }, showChanges = false, legendId = 'comparison-legend') {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', `${label} · ${date}`);
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Браузер не поддерживает отображение снимка.');
  const frame = context.createImageData(width, height);
  for (let i = 0, j = 0; i < pixels.length; i += 3, j += 4) {
    frame.data[j] = pixels[i];
    frame.data[j + 1] = pixels[i + 1];
    frame.data[j + 2] = pixels[i + 2];
    frame.data[j + 3] = 255;
  }
  context.putImageData(frame, 0, 0);
  const image = document.createElement('div');
  image.className = 'comparison-image';
  image.append(canvas);
  if (showChanges) {
    image.dataset.hasChanges = 'true';
    const overlay = document.createElement('canvas');
    overlay.className = 'comparison-overlay';
    overlay.width = width;
    overlay.height = height;
    overlay.setAttribute('aria-hidden', 'true');

    const outlines = document.createElementNS(SVG_NS, 'svg');
    outlines.setAttribute('class', 'comparison-outlines');
    outlines.setAttribute('viewBox', `0 0 ${width} ${height}`);
    outlines.setAttribute('preserveAspectRatio', 'none');
    outlines.setAttribute('aria-hidden', 'true');
    const baseOutline = document.createElementNS(SVG_NS, 'path');
    baseOutline.setAttribute('class', 'comparison-outline-base');
    const selectedOutline = document.createElementNS(SVG_NS, 'path');
    selectedOutline.setAttribute('class', 'comparison-outline-selected');
    outlines.append(baseOutline, selectedOutline);

    canvas.setAttribute('aria-describedby', legendId);
    image.append(overlay, outlines);
  }
  const caption = element('figcaption', label);
  const time = element('time', date);
  time.dateTime = date;
  caption.append(time);
  const figure = document.createElement('figure');
  figure.append(image, caption);
  return figure;
}

function openComparisonModal() {
  if (!comparisonData) return;
  const { beforeDate, before, currentDate, current, grid, hasChanges } = comparisonData;
  ui['comparison-modal'].style.setProperty('--comparison-aspect', String(grid.width / grid.height));
  ui['comparison-modal-frames'].replaceChildren(
    comparisonFrame('Сезонный снимок', beforeDate, before, grid),
    comparisonFrame('Снимок анализа', currentDate, current, grid, hasChanges, 'comparison-modal-legend'),
  );
  ui['comparison-modal-legend'].hidden = !hasChanges;
  if (!ui['comparison-modal'].open) ui['comparison-modal'].showModal();
  if (hasChanges) drawComparisonChanges();
}

// Historical frames ordered by how clear they are over the change zones
// (NaN in scene.values marks cloud, shadow or nodata after the SCL mask).
// Without zones, the share of usable pixels in the whole window decides.
function rankReferences(baseline) {
  const zone = [];
  signalsLayer.eachLayer((layer) => zone.push(...layer.feature.properties.pixelIndices));
  const clearShare = (scene) => (zone.length
    ? zone.reduce((count, i) => count + Number.isFinite(scene.values[i]), 0) / zone.length
    : scene.fraction);
  return baseline.flat()
    .filter(({ visual }) => visual?.href)
    .map((scene, order) => ({ scene, order, clear: clearShare(scene) }))
    .sort((a, b) => b.clear - a.clear || b.scene.fraction - a.scene.fraction || a.order - b.order)
    .map(({ scene }) => scene);
}

// Try the ranked frames one by one: a 404 or a broken COG must not hide the
// comparison while another historical frame is readable. Abort stops the loop.
async function firstReadable(candidates, grid, signal) {
  let lastError = new Error('Нет доступных исторических кадров.');
  for (const scene of candidates) {
    signal.throwIfAborted();
    try {
      return { scene, pixels: await readTrueColor(scene.visual, grid, signal) };
    } catch (error) {
      if (signal.aborted) throw error;
      lastError = error;
    }
  }
  throw lastError;
}

async function renderComparison({ recent, baseline, grid }, signal) {
  // The analysis frame stays the scene the change mask was built on.
  const latest = recent?.[0];
  if (!latest || !baseline?.length) return;
  const candidates = rankReferences(baseline);
  const status = ui['comparison-status'];
  ui.comparison.hidden = false;
  ui['comparison-expand'].hidden = true;
  status.hidden = false;
  if (!candidates.length || !latest.visual?.href) {
    status.textContent = 'Для сравнения не хватает цветных снимков этой области.';
    return;
  }
  status.textContent = 'Загружаем цветные снимки…';
  try {
    const [{ scene: reference, pixels: before }, current] = await Promise.all([
      firstReadable(candidates, grid, signal),
      readTrueColor(latest.visual, grid, signal),
    ]);
    signal.throwIfAborted();
    const hasChanges = signalsLayer.getLayers().length > 0;
    comparisonData = {
      beforeDate: reference.date,
      before,
      currentDate: latest.date,
      current,
      grid,
      hasChanges,
    };
    ui['comparison-frames'].replaceChildren(
      comparisonFrame('Сезонный снимок', reference.date, before, grid),
      comparisonFrame('Снимок анализа', latest.date, current, grid, hasChanges),
    );
    ui['comparison-expand'].hidden = false;
    drawComparisonChanges();
    status.hidden = true;
  } catch (error) {
    status.textContent = signal.aborted ? 'Загрузка снимков остановлена.'
      : `Не удалось загрузить цветные снимки. ${error.message}`;
  }
}

function renderResults(result) {
  if (result.recent?.length) {
    const scene = result.recent[0];
    ui.used.textContent = `${scene.date} · ${Math.round(scene.fraction * 100)}%`;
  }
  if (result.state !== 'ready') {
    ui.empty.textContent = labels[result.state];
    showStatus(result.failures ? `${labels[result.state]} Пропущено файлов сцен с ошибками: ${result.failures}.`
      : labels[result.state]);
    return;
  }
  const { features, valid } = detectChanges(result);
  if (!valid) {
    ui.empty.textContent = 'Слишком мало сопоставимых пикселей между свежей сценой и сезонной базой.';
    showStatus(ui.empty.textContent);
    return;
  }
  ui.count.textContent = String(features.length);
  ui.empty.hidden = Boolean(features.length);
  ui.empty.textContent = 'Участков, прошедших порог изменения, в этом прогоне нет.';
  const shown = features.slice(0, 40);
  signalsLayer.addData({ type: 'FeatureCollection', features: shown });
  signalsLayer.eachLayer((layer) => {
    const p = layer.feature.properties;
    const button = element('button', `Участок ${p.rank}`);
    button.type = 'button';
    button.className = 'result-item';
    button.dataset.rank = p.rank;
    button.setAttribute('aria-pressed', 'false');
    button.append(element('span', `${p.previousDate ? 'Повторный · ' : ''}${formatArea(p.squareMeters)}`));
    button.addEventListener('click', () => {
      selectSignal(layer.feature, layer);
      map.fitBounds(layer.getBounds(), { padding: [32, 32], maxZoom: 17 });
    });
    const item = document.createElement('li');
    item.append(button);
    ui['result-list'].append(item);
  });
  showStatus(`Готово · базовых сезонов: ${result.baseline.length}.${shown.length < features.length ? ` Показаны первые ${shown.length}.` : ''}${
    result.latestPixelsAvailable ? '' : ' GeoTIFF для последнего продукта CDSE ещё недоступен.'}${
    result.failures ? ` Пропущено файлов сцен с ошибками: ${result.failures}.` : ''}`);
}

function displayCatalog(catalog) {
  const product = latestProduct(catalog);
  ui.latest.textContent = product ? product.properties.datetime.slice(0, 10) : '—';
  ui.checked.textContent = new Date().toISOString().slice(11, 19);
  return product;
}

async function runScan(catalog) {
  if (running || !ui.end.reportValidity()) return;
  probe?.abort();
  const controller = new AbortController();
  running = controller;
  clearResults();
  [ui.run, ui.region, ui.end, ui.historical, ui.auto, ui.pick].forEach((control) => { control.disabled = true; });
  ui.stop.hidden = false;
  ui.progress.hidden = false;
  showStatus('Ищем сцены в каталоге Copernicus…');
  const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(180000)]);
  try {
    const result = await scanSentinel(area, ui.end.value, signal, showStatus, catalog);
    signal.throwIfAborted();
    const product = displayCatalog(result.catalog);
    scannedProduct = result.latestPixelsAvailable ? product?.id ?? null : null;
    renderResults(result);
    await renderComparison(result, signal);
  } catch (error) {
    if (controller.signal.aborted) showStatus('Сканирование остановлено.');
    else if (signal.aborted) showStatus('Истекло время ожидания снимков. Повторите проверку.', true);
    else showStatus(`Сканирование прервано. ${error.message}`, true);
  } finally {
    running = null;
    [ui.run, ui.region, ui.end, ui.historical, ui.auto, ui.pick].forEach((control) => { control.disabled = false; });
    ui.stop.hidden = true;
    ui.progress.hidden = true;
  }
}

async function refreshCatalog(auto = false) {
  if (running || !ui.end.validity.valid) return;
  probe?.abort();
  const controller = new AbortController();
  probe = controller;
  if (!auto) showStatus('Запрашиваем каталог Copernicus…');
  try {
    const catalog = await currentCatalog(area, ui.end.value, controller.signal);
    controller.signal.throwIfAborted();
    const product = displayCatalog(catalog);
    if (auto && product && product.id !== scannedProduct) await runScan(catalog);
    else if (!auto) showStatus(product ? 'Каталог подключён. Можно проверить область.' : labels.no_catalog);
  } catch (error) {
    if (!controller.signal.aborted) showStatus(`Каталог Copernicus недоступен. ${error.message}`, true);
  }
}

function fit() { map.fitBounds(leafletBounds(area), { padding: [38, 38], maxZoom: 16 }); }
function changeArea(bounds) {
  area = bounds;
  scannedProduct = null;
  boundary.setBounds(leafletBounds(area));
  fit();
  clearResults();
}

ui.end.max = today();
ui.end.min = '2019-01-01';
ui.end.value = today();
fit();
ui.fit.addEventListener('click', fit);
ui.context.addEventListener('change', () => ui.context.checked ? archiveLayers.addTo(map) : archiveLayers.remove());
ui.detector.addEventListener('change', () => {
  ui['detector-key'].hidden = !ui.detector.checked || !hasUnexplained;
  if (ui.detector.checked) detectorLayer.addTo(map);
  else {
    detectorLayer.remove();
    if (ui.detail.dataset.layer === 'detector') ui.detail.hidden = true;
  }
});
ui.run.addEventListener('click', () => runScan());
ui.stop.addEventListener('click', () => running?.abort());
ui['comparison-expand'].addEventListener('click', openComparisonModal);
ui['comparison-modal-close'].addEventListener('click', () => ui['comparison-modal'].close());
ui['comparison-modal'].addEventListener('click', (event) => {
  if (event.target === ui['comparison-modal']) ui['comparison-modal'].close();
});
ui['comparison-modal'].addEventListener('close', () => {
  ui['comparison-modal-frames'].replaceChildren();
  ui['comparison-modal-legend'].hidden = true;
});
ui.region.addEventListener('change', () => {
  if (!regions[ui.region.value]) return;
  changeArea(regions[ui.region.value]);
  refreshCatalog();
});
ui.end.addEventListener('change', () => {
  scannedProduct = null;
  clearResults();
  if (ui.end.value !== today()) ui.auto.checked = false;
  refreshCatalog();
});
ui.historical.addEventListener('click', () => {
  ui.region.value = 'halsteren';
  ui.end.value = '2024-08-17';
  ui.auto.checked = false;
  changeArea(HOME);
  runScan();
});
ui.auto.addEventListener('change', () => {
  if (!ui.auto.checked) return;
  ui.end.max = today();
  ui.end.value = today();
  refreshCatalog(true);
});
ui.pick.addEventListener('click', () => {
  selecting = !selecting;
  ui.pick.setAttribute('aria-pressed', String(selecting));
  ui.map.classList.toggle('map-picking', selecting);
  if (selecting && !running) showStatus('Нажмите на карту, чтобы выбрать центр области.');
});
map.on('click', ({ latlng: { lat, lng } }) => {
  if (!selecting || running) return;
  if (lat < 49.4 || lat > 54 || lng < 2.4 || lng > 7.3) {
    showStatus('Выберите центр в пределах Нидерландов или Бельгии.', true);
    return;
  }
  selecting = false;
  ui.pick.setAttribute('aria-pressed', 'false');
  ui.map.classList.remove('map-picking');
  ui.region.value = 'custom';
  changeArea([lng - 0.01, lat - 0.006, lng + 0.01, lat + 0.006]);
  refreshCatalog();
});
setInterval(() => {
  if (ui.auto.checked && !document.hidden && !running) {
    ui.end.max = today();
    ui.end.value = today();
    refreshCatalog(true);
  }
}, 15 * 60 * 1000);
refreshCatalog();
