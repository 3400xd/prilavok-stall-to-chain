/** Clean, unslopped SVG charts: dual-mode daily chart (revenue/expenses or cash line) & adaptation curve. */

import { formatMoney, formatNumber } from "./format.js";

export function renderDailyChart(container, series, mode = "bars") {
  if (!series || series.length === 0) {
    container.innerHTML =
      '<div class="chart-empty">Проведите продажи или симулируйте 1 день, чтобы увидеть динамику</div>';
    return;
  }

  if (mode === "cash") {
    renderCashLineChart(container, series);
    return;
  }

  const width = Math.max(520, container.clientWidth || 640);
  const height = 252;
  const pad = { top: 18, right: 16, bottom: 32, left: 68 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const maxVal = Math.max(1000, ...series.map((d) => Math.max(d.revenue, d.expenses)));
  const step = Math.pow(10, Math.floor(Math.log10(maxVal))) / 2;
  const yMax = Math.ceil(maxVal / step) * step;

  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const groupW = plotW / Math.max(1, series.length);
  const barW = Math.max(6, Math.min(20, groupW * 0.34));
  const barGap = 3;

  let gridHtml = "";
  for (const t of ticks) {
    const y = pad.top + plotH * (1 - t);
    const val = Math.round(yMax * t);
    gridHtml += `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}"
            stroke="rgba(28,25,21,0.08)" stroke-width="1" />
      <text x="${pad.left - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end"
            fill="#70685D" font-size="11" font-family="JetBrains Mono, monospace">${formatNumber(val)}</text>
    `;
  }

  let barsHtml = "";
  const labelStride = series.length > 14 ? 2 : 1;

  series.forEach((d, idx) => {
    const cx = pad.left + idx * groupW + groupW / 2;
    const revH = (d.revenue / yMax) * plotH;
    const expH = (d.expenses / yMax) * plotH;

    const revX = cx - barW - barGap / 2;
    const expX = cx + barGap / 2;
    const revY = pad.top + plotH - revH;
    const expY = pad.top + plotH - expH;

    const titleText = `День ${d.day}: выручка ${formatMoney(d.revenue)}, расходы ${formatMoney(d.expenses)}, продано ${d.units_sold} шт.`;

    barsHtml += `
      <g>
        <title>${titleText}</title>
        <rect x="${revX.toFixed(1)}" y="${revY.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1, revH).toFixed(1)}"
              rx="3" fill="#1F6B4D" />
        <rect x="${expX.toFixed(1)}" y="${expY.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1, expH).toFixed(1)}"
              rx="3" fill="#C6BEB1" />
      </g>
    `;

    if (idx % labelStride === 0 || idx === series.length - 1) {
      barsHtml += `
        <text x="${cx.toFixed(1)}" y="${height - 10}" text-anchor="middle"
              fill="#70685D" font-size="11" font-family="JetBrains Mono, monospace">Д${d.day}</text>
      `;
    }
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="Динамика выручки и расходов по дням">
      ${gridHtml}
      ${barsHtml}
    </svg>
  `;
}

function renderCashLineChart(container, series) {
  const width = Math.max(520, container.clientWidth || 640);
  const height = 252;
  const pad = { top: 18, right: 20, bottom: 32, left: 68 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const values = series.map((d) => d.closing_cash);
  const maxVal = Math.max(10000, ...values);
  const step = Math.pow(10, Math.floor(Math.log10(maxVal))) / 2;
  const yMax = Math.ceil(maxVal / step) * step;

  const ticks = [0, 0.25, 0.5, 0.75, 1];
  let gridHtml = "";
  for (const t of ticks) {
    const y = pad.top + plotH * (1 - t);
    const val = Math.round(yMax * t);
    gridHtml += `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}"
            stroke="rgba(28,25,21,0.08)" stroke-width="1" />
      <text x="${pad.left - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end"
            fill="#70685D" font-size="11" font-family="JetBrains Mono, monospace">${formatNumber(val)}</text>
    `;
  }

  const pts = series.map((d, idx) => {
    const x =
      series.length === 1
        ? pad.left + plotW / 2
        : pad.left + (idx / (series.length - 1)) * plotW;
    const y = pad.top + plotH * (1 - d.closing_cash / yMax);
    return { x, y, d };
  });

  const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const areaPath =
    `${linePath} L${pts[pts.length - 1].x.toFixed(1)},${(pad.top + plotH).toFixed(1)} ` +
    `L${pts[0].x.toFixed(1)},${(pad.top + plotH).toFixed(1)} Z`;

  const labelStride = series.length > 14 ? 2 : 1;
  let dotsHtml = "";
  pts.forEach((p, idx) => {
    dotsHtml += `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.5" fill="#FDFCF9" stroke="#1F6B4D" stroke-width="2">
        <title>День ${p.d.day}: касса на закрытии ${formatMoney(p.d.closing_cash)}</title>
      </circle>
    `;
    if (idx % labelStride === 0 || idx === pts.length - 1) {
      dotsHtml += `
        <text x="${p.x.toFixed(1)}" y="${height - 10}" text-anchor="middle"
              fill="#70685D" font-size="11" font-family="JetBrains Mono, monospace">Д${p.d.day}</text>
      `;
    }
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="Динамика кассы магазина по дням">
      ${gridHtml}
      <path d="${areaPath}" fill="rgba(31, 107, 77, 0.08)" />
      <path d="${linePath}" fill="none" stroke="#1F6B4D" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />
      ${dotsHtml}
    </svg>
  `;
}

export function renderAdaptationCurve(container, seriesItem, bounds = { min: 0.55, max: 2.2 }) {
  if (!seriesItem || !seriesItem.points || seriesItem.points.length < 2) {
    container.innerHTML =
      '<div class="chart-empty">Запустите симуляцию на несколько дней, чтобы увидеть траекторию множителя спроса</div>';
    return;
  }

  const ptsRaw = seriesItem.points.slice(-32);
  const width = Math.max(520, container.clientWidth || 720);
  const height = 210;
  const pad = { top: 16, right: 20, bottom: 28, left: 52 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const yMin = bounds.min;
  const yMax = bounds.max;
  const yFor = (v) => pad.top + plotH * (1 - (v - yMin) / (yMax - yMin));

  const refTicks = [0.55, 1.0, 1.5, 2.2];
  let gridHtml = "";
  for (const val of refTicks) {
    const y = yFor(val);
    const isBase = Math.abs(val - 1.0) < 0.01;
    gridHtml += `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}"
            stroke="${isBase ? "rgba(28,25,21,0.28)" : "rgba(28,25,21,0.08)"}"
            stroke-dasharray="${isBase ? "4 4" : ""}" stroke-width="1" />
      <text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end"
            fill="${isBase ? "#1C1915" : "#70685D"}" font-size="11" font-family="JetBrains Mono, monospace">×${val.toFixed(2)}</text>
    `;
  }

  const pts = ptsRaw.map((p, idx) => ({
    x: pad.left + (idx / Math.max(1, ptsRaw.length - 1)) * plotW,
    y: yFor(p.multiplier),
    day: p.day,
    multiplier: p.multiplier,
  }));

  const path = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const stride = pts.length > 14 ? Math.ceil(pts.length / 10) : 1;
  let markersHtml = "";
  pts.forEach((p, idx) => {
    markersHtml += `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3" fill="#FDFCF9" stroke="#1F6B4D" stroke-width="1.8">
        <title>День ${p.day}: множитель ×${p.multiplier.toFixed(2)}</title>
      </circle>
    `;
    if (idx % stride === 0 || idx === pts.length - 1) {
      markersHtml += `
        <text x="${p.x.toFixed(1)}" y="${height - 8}" text-anchor="middle"
              fill="#70685D" font-size="11" font-family="JetBrains Mono, monospace">Д${p.day}</text>
      `;
    }
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="Траектория адаптивного множителя спроса">
      ${gridHtml}
      <path d="${path}" fill="none" stroke="#1F6B4D" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />
      ${markersHtml}
    </svg>
  `;
}
