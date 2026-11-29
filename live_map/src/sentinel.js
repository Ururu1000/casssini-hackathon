import { GeoTIFF } from 'geotiff';
import proj4 from 'proj4';

const CDSE = 'https://stac.dataspace.copernicus.eu/v1/search';
const EARTH = 'https://earth-search.aws.element84.com/v1/search';
const DAY = 86400000;
const WINDOW = 42;
const MIN_COVERAGE = 0.45;
const MAX_WINDOW_PIXELS = 130000;
const S2_PRODUCT = /^(S2[A-Z])_MSIL2A_(\d{8}T\d{6})_N\d+_R\d+_(T\w{5})_/;

export const today = () => new Date().toISOString().slice(0, 10);
const dateMs = (value) => Date.parse(`${value}T00:00:00Z`);
const daysBetween = (a, b) => Math.abs(dateMs(a) - dateMs(b)) / DAY;
const shiftDays = (value, n) => new Date(dateMs(value) + n * DAY).toISOString().slice(0, 10);

function sameSeason(date, yearsBack) {
  const [year, month, day] = date.split('-').map(Number);
  const targetYear = year - yearsBack;
  const lastDay = new Date(Date.UTC(targetYear, month, 0)).getUTCDate();
  return `${targetYear}-${String(month).padStart(2, '0')}-${String(Math.min(day, lastDay)).padStart(2, '0')}`;
}

async function search(endpoint, area, from, to, signal) {
  const url = new URL(endpoint);
  url.search = new URLSearchParams({
    collections: 'sentinel-2-l2a', bbox: area.join(','), limit: '70',
    datetime: `${from}T00:00:00Z/${to}T23:59:59Z`,
  });
  const response = await fetch(url, { signal: AbortSignal.any([signal, AbortSignal.timeout(25000)]) });
  if (!response.ok) throw new Error(`${url.hostname} · HTTP ${response.status}`);
  const result = await response.json();
  if (!Array.isArray(result.features)) throw new Error(`${url.hostname} returned an unexpected response.`);
  return result.features;
}

const productKey = (id) => id?.match(S2_PRODUCT)?.slice(1).join('_');
const acquired = (scene) => scene.properties.datetime.slice(0, 10);

export function currentCatalog(area, end, signal) {
  return search(CDSE, area, shiftDays(end, -WINDOW), end, signal);
}

export function latestProduct(features) {
  return features.reduce((latest, feature) => (
    !latest || feature.properties.datetime > latest.properties.datetime ? feature : latest
  ), null);
}

function matchingScenes(catalog, imagery) {
  const byProduct = new Map(catalog.map((f) => [productKey(f.id), f]));
  return imagery.flatMap((scene) => {
    const key = productKey(scene.properties['s2:product_uri']);
    const product = key && byProduct.get(key);
    return product && ['red', 'nir', 'scl'].every((band) => scene.assets?.[band]?.href)
      ? [{ scene, product, date: acquired(product), tile: key.split('_').at(-1) }]
      : [];
  });
}

function gridFor(scene, area) {
  const red = scene.assets.red;
  const [step, crossX, x, crossY, stepY, y] = red['proj:transform'] ?? [];
  const [rows, columns] = red['proj:shape'] ?? [];
  const epsg = red['proj:code'] ?? scene.properties['proj:code'] ?? `EPSG:${scene.properties['proj:epsg'] ?? red['proj:epsg']}`;
  if (step !== 10 || stepY !== -10 || crossX || crossY || !/^EPSG:3263[12]$/.test(epsg)) return null;
  const utm = `+proj=utm +zone=${epsg.slice(-2)} +datum=WGS84 +units=m +no_defs`;
  const projection = proj4('WGS84', utm);
  const [west, south, east, north] = area;
  const corners = [[west, south], [east, south], [west, north], [east, north]].map((point) => projection.forward(point));
  const xs = corners.map(([easting]) => easting);
  const ys = corners.map(([, northing]) => northing);
  const left = Math.floor((Math.min(...xs) - x) / step);
  const top = Math.floor((y - Math.max(...ys)) / step);
  const right = Math.ceil((Math.max(...xs) - x) / step);
  const bottom = Math.ceil((y - Math.min(...ys)) / step);
  const width = right - left, height = bottom - top;
  if (!(left >= 0 && top >= 0 && right <= columns && bottom <= rows) || width * height > MAX_WINDOW_PIXELS) return null;
  return { transform: red['proj:transform'], width, height, step, projection,
    window: [left, top, right, bottom], west: x + left * step, north: y - top * step };
}

function safeCog(href) {
  const url = new URL(href);
  if (url.protocol !== 'https:' || !['sentinel-cogs.s3.us-west-2.amazonaws.com',
    'e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com'].includes(url.hostname)) {
    throw new Error('Unexpected satellite GeoTIFF address.');
  }
  return url;
}

async function openCog(asset, signal) {
  const url = safeCog(asset.href);
  const source = {
    // S3 does not expose Content-Range to all browser origins. Each request asks for a
    // single range, so the decoder can receive it directly, without parsing that header.
    fetch(slices, requestSignal) {
      return Promise.all(slices.map(async ({ offset, length }) => {
        const signals = [signal, AbortSignal.timeout(25000)];
        if (requestSignal) signals.push(requestSignal);
        const headers = { Range: `bytes=${offset}-${offset + length - 1}` };
        const response = await fetch(url, { headers, signal: AbortSignal.any(signals) });
        if (response.status !== 206) {
          response.body?.cancel().catch(() => {});
          throw new Error(`The storage did not return the GeoTIFF window (HTTP ${response.status}).`);
        }
        const data = await response.arrayBuffer();
        if (!data.byteLength || data.byteLength > length) {
          throw new Error('Received a wrong GeoTIFF range.');
        }
        return data;
      }));
    },
  };
  const tiff = await GeoTIFF.fromSource(source, {}, signal);
  return tiff.getImage();
}

function imageOnGrid(image, grid) {
  const [step, , x, , stepY, y] = grid.transform;
  const [fileX, fileY] = image.getOrigin();
  const [fileStep, fileStepY] = image.getResolution();
  return x === fileX && y === fileY && step === fileStep && stepY === fileStepY;
}

export async function readTrueColor(asset, grid, signal) {
  const image = await openCog(asset, signal);
  const [, , right, bottom] = grid.window;
  if (!imageOnGrid(image, grid) || right > image.getWidth() || bottom > image.getHeight()) {
    throw new Error('The colour image does not match the analysis window.');
  }
  const pixels = await image.readRGB({ window: grid.window, signal });
  if (!(pixels instanceof Uint8Array || pixels instanceof Uint8ClampedArray)
    || pixels.length !== grid.width * grid.height * 3) {
    throw new Error('Unknown colour image format.');
  }
  return pixels;
}

export async function ndviWindow(scene, grid, signal) {
  const { red, nir, scl } = scene.assets;
  if (red['proj:transform']?.slice(0, 6).join() !== grid.transform.slice(0, 6).join()) return null;
  const classification = await openCog(scl, signal);
  const [sx, sy] = classification.getOrigin();
  const [dx, dy] = classification.getResolution();
  if (!(dx > 0 && dy < 0)) throw new Error('Unknown Sentinel‑2 mask orientation.');
  const col = (x) => Math.floor((grid.west + (x + 0.5) * grid.step - sx) / dx);
  const row = (y) => Math.floor((grid.north - (y + 0.5) * grid.step - sy) / dy);
  const left = col(0), top = row(0), right = col(grid.width - 1) + 1, bottom = row(grid.height - 1) + 1;
  const classes = await classification.readRasters({ window: [left, top, right, bottom], samples: [0], interleave: true, signal });
  const land = new Uint8Array(grid.height * grid.width);
  let clear = 0;
  for (let y = 0; y < grid.height; y++) {
    for (let x = 0; x < grid.width; x++) {
      const code = classes[(row(y) - top) * (right - left) + col(x) - left];
      if (code === 4 || code === 5) { land[y * grid.width + x] = 1; clear++; }
    }
  }
  if (clear / land.length < MIN_COVERAGE) return null;

  const [redImage, nirImage] = await Promise.all([openCog(red, signal), openCog(nir, signal)]);
  if (![redImage, nirImage].every((image) => imageOnGrid(image, grid))) {
    throw new Error('The B04 and B08 grids do not match the analysis window.');
  }
  const options = { window: grid.window, samples: [0], interleave: true, signal };
  const [redValues, nirValues] = await Promise.all([redImage.readRasters(options), nirImage.readRasters(options)]);
  const offsetApplied = scene.properties['earthsearch:boa_offset_applied'] === true;
  const calibration = (band) => {
    const [{ scale, offset, nodata }] = band['raster:bands'] ?? [{}];
    if (!Number.isFinite(scale) || !Number.isFinite(offset)) throw new Error('The scene has no NDVI calibration.');
    return { scale, offset: offsetApplied ? 0 : offset, nodata };
  };
  const r = calibration(red), n = calibration(nir);
  const values = new Float32Array(land.length).fill(NaN);
  let valid = 0;
  for (let i = 0; i < land.length; i++) {
    if (!land[i] || redValues[i] === (r.nodata ?? 0) || nirValues[i] === (n.nodata ?? 0)) continue;
    const a = redValues[i] * r.scale + r.offset, b = nirValues[i] * n.scale + n.offset;
    if (a < 0 || b < 0 || a + b <= 0) continue;
    values[i] = (b - a) / (a + b);
    valid++;
  }
  return valid / values.length >= MIN_COVERAGE ? { values, fraction: valid / values.length } : null;
}

async function usableScenes(candidates, grid, limit, signal, report) {
  const rows = [];
  let failed = 0, lastError;
  for (const item of candidates) {
    signal.throwIfAborted();
    if (rows.some(({ date }) => daysBetween(date, item.date) < 3)) continue;
    report(item.date);
    try {
      const image = await ndviWindow(item.scene, grid, signal);
      if (image) rows.push({ ...image, date: item.date, id: item.product.id, visual: item.scene.assets.visual });
      if (rows.length === limit) break;
    } catch (error) {
      signal.throwIfAborted();
      failed++;
      lastError = error;
    }
  }
  if (!rows.length && failed && failed === candidates.length) throw lastError;
  return { rows, failed };
}

export async function scanSentinel(area, end, signal, report, useCatalog) {
  const [catalog, imagery] = await Promise.all([
    useCatalog ?? currentCatalog(area, end, signal), search(EARTH, area, shiftDays(end, -WINDOW), end, signal),
  ]);
  const candidates = matchingScenes(catalog, imagery).sort((a, b) =>
    b.date.localeCompare(a.date) || b.scene.id.localeCompare(a.scene.id));
  const latestKey = productKey(latestProduct(catalog)?.id);
  const latestPixelsAvailable = candidates.some(({ product }) => productKey(product.id) === latestKey);
  const template = candidates.find(({ scene }) => gridFor(scene, area));
  if (!template) return { catalog, state: catalog.length ? 'unmatched' : 'no_catalog' };
  const grid = gridFor(template.scene, area);
  const recent = await usableScenes(candidates.filter(({ tile }) => tile === template.tile).slice(0, 16),
    grid, 2, signal, (day) => report(`Scene ${day} · checking clouds and pixels`));
  if (!recent.rows.length) return { catalog, latestPixelsAvailable, state: 'clouds', failures: recent.failed };
  const reference = await Promise.all([1, 2, 3].map(async (yearsBack) => {
    const anchor = sameSeason(recent.rows[0].date, yearsBack);
    const start = shiftDays(anchor, -19), finish = shiftDays(anchor, 19);
    const [products, cogs] = await Promise.all([search(CDSE, area, start, finish, signal), search(EARTH, area, start, finish, signal)]);
    const possible = matchingScenes(products, cogs).filter(({ tile }) => tile === template.tile)
      .sort((a, b) => daysBetween(a.date, anchor) - daysBetween(b.date, anchor)
        || b.scene.id.localeCompare(a.scene.id)).slice(0, 10);
    return usableScenes(possible, grid, 2, signal,
      (day) => report(`Building the seasonal baseline · checking ${day}`));
  }));
  const baseline = reference.filter(({ rows }) => rows.length).map(({ rows }) => rows);
  return { catalog, latestPixelsAvailable, grid, recent: recent.rows, baseline,
    failures: recent.failed + reference.reduce((count, entry) => count + entry.failed, 0),
    state: baseline.length >= 2 ? 'ready' : 'short_baseline' };
}
