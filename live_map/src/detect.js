const THRESHOLD = 0.20;
const MIN_PIXELS = 4;

function median(values) {
  const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
  const center = Math.floor(sorted.length / 2);
  if (!sorted.length) return NaN;
  return sorted.length % 2 ? sorted[center] : (sorted[center - 1] + sorted[center]) / 2;
}

function compare(scene, reference) {
  const differences = Array.from(scene.values, (v, i) => reference[i] >= 0.35 ? v - reference[i] : NaN);
  const level = median(differences);
  return differences.map((value) => value - level);
}

function componentBounds(indices, grid) {
  let left = grid.width, top = grid.height, right = 0, bottom = 0;
  for (const i of indices) {
    const col = i % grid.width, row = Math.floor(i / grid.width);
    left = Math.min(left, col);
    right = Math.max(right, col + 1);
    top = Math.min(top, row);
    bottom = Math.max(bottom, row + 1);
  }
  const west = grid.west + left * grid.step;
  const east = grid.west + right * grid.step;
  const north = grid.north - top * grid.step;
  const south = grid.north - bottom * grid.step;
  return [[west, south], [east, south], [east, north], [west, north], [west, south]]
    .map((point) => grid.projection.inverse(point));
}

export function detectChanges({ grid, baseline, recent }) {
  const reference = new Float32Array(grid.width * grid.height).fill(NaN);
  for (let i = 0; i < reference.length; i++) {
    const values = baseline.map((season) => median(season.map((scene) => scene.values[i]))).filter(Number.isFinite);
    if (values.length >= 2) reference[i] = median(values);
  }
  const [latest, previous] = recent;
  const current = compare(latest, reference);
  const comparable = current.filter(Number.isFinite).length;
  if (comparable < Math.max(16, reference.length * 0.15)) return { comparable, valid: false, features: [] };
  const earlier = previous ? compare(previous, reference) : null;
  const pending = Uint8Array.from(current, (drop) => drop <= -THRESHOLD ? 1 : 0);
  const features = [];
  for (let start = 0; start < pending.length; start++) {
    if (!pending[start]) continue;
    const group = [start];
    pending[start] = 0;
    for (let index = 0; index < group.length; index++) {
      const pixel = group[index], x = pixel % grid.width;
      const neighbors = [pixel - grid.width, pixel + grid.width];
      if (x > 0) neighbors.push(pixel - 1);
      if (x < grid.width - 1) neighbors.push(pixel + 1);
      for (const neighbor of neighbors) {
        if (!pending[neighbor]) continue;
        pending[neighbor] = 0;
        group.push(neighbor);
      }
    }
    if (group.length < MIN_PIXELS) continue;
    const overlap = earlier ? group.filter((i) => earlier[i] <= -THRESHOLD).length : 0;
    const repeated = overlap >= Math.max(MIN_PIXELS, Math.ceil(group.length / 2));
    features.push({
      type: 'Feature', geometry: { type: 'Polygon', coordinates: [componentBounds(group, grid)] },
      properties: {
        kind: 'live', squareMeters: group.length * grid.step ** 2,
        drop: -median(group.map((i) => current[i])), current: median(group.map((i) => latest.values[i])),
        baseline: median(group.map((i) => reference[i])), date: latest.date, sceneId: latest.id,
        previousDate: repeated ? previous.date : null,
        pixelIndices: group,
      },
    });
  }
  features.sort((a, b) => Number(Boolean(b.properties.previousDate)) - Number(Boolean(a.properties.previousDate))
    || b.properties.drop - a.properties.drop);
  features.forEach(({ properties }, index) => { properties.rank = index + 1; });
  return { comparable, valid: true, features };
}
