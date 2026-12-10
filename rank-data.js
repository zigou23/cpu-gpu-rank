function powerPerWatt(score, watts) {
  if (score == null || watts == null || watts === 0) return null;
  const ratio = score / watts;
  // Match Python's round(value, 1) at exact halfway points.
  if (Math.abs(ratio) % 0.5 === 0.25) return Math.round(ratio * 5) / 5;
  return Number(ratio.toFixed(1));
}

function decodeRankings(data) {
  if (Array.isArray(data)) return data;
  const { b: brands, c: categories, cols, d: rows } = data;
  const aliases = { multi: "multi_score", single: "single_score", g3d: "g3d_mark", vram: "vram_mb" };
  const fields = cols.slice(3).map(column => aliases[column] ?? column);
  return rows.map(([name, brand, category, ...numbers]) => {
    const row = { name, brand: brands[brand], category: categories[category] };
    fields.forEach((field, index) => {
      const value = numbers[index];
      row[field] = value === -1 ? null : value;
    });
    if ("multi_score" in row) {
      row.power_perf_tdp = powerPerWatt(row.multi_score, row.tdp);
      row.power_perf_tdp_up = powerPerWatt(row.multi_score, row.tdp_up);
    } else {
      row.power_perf = powerPerWatt(row.g3d_mark, row.tdp);
    }
    return row;
  });
}

async function loadRankings(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`無法載入 ${path} (${response.status})`);
  return decodeRankings(await response.json());
}
