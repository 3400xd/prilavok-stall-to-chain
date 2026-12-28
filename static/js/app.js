/** Main frontend controller for Prilavok retail simulation game. */

import { api } from "./api.js";
import { renderAdaptationCurve, renderDailyChart } from "./chart.js";
import {
  escapeHtml,
  formatMoney,
  formatMultiplier,
  formatNumber,
  formatSignedMoney,
  OP_TYPE_META,
  SOURCE_LABELS,
} from "./format.js";
import { hydrateIcons, iconSvg } from "./icons.js";
import { sound } from "./sound.js";
import { StoreWorldCanvas } from "./world_canvas.js";

const TAB_TITLES = {
  overview: "Торговый зал",
  inventory: "Товары и склад",
  ledger: "Журнал и сверка",
  automation: "Автоматизация",
  adaptation: "Адаптация спроса",
};

const appState = {
  activeTab: "overview",
  selectedStoreId: null, // null = all active stores (on stage 1-2 effectively the single active store)
  snapshot: null,
  busy: false,
  chartMode: "bars",
  liveTimer: null,
  liveRunning: false,
  selectedCurveKey: null,
  invFilters: {
    search: "",
    category: "all",
    stock_filter: "all",
    sort_by: "id",
  },
  opsFilters: {
    search: "",
    op_type: "all",
    source: "all",
    day_from: "",
    day_to: "",
    page: 1,
    page_size: 25,
  },
  opsData: null,
};

let worldCanvas = null;
let pendingConfirmAction = null;

function $(id) {
  return document.getElementById(id);
}

function showToast(message, variant = "info") {
  const region = $("toast-region");
  // Keep at most 2 visible toasts so notifications never cover content
  while (region.children.length >= 2) {
    region.firstElementChild.remove();
  }
  const el = document.createElement("div");
  el.className = `toast toast-${variant}`;
  el.title = "Нажмите, чтобы скрыть";
  el.innerHTML = `<span class="toast-dot"></span><span>${escapeHtml(message)}</span>`;
  el.addEventListener("click", () => el.remove());
  region.appendChild(el);
  setTimeout(() => {
    if (!el.isConnected) return;
    el.style.opacity = "0";
    el.style.transform = "translateY(6px)";
    el.style.transition = "opacity 160ms ease, transform 160ms ease";
    setTimeout(() => el.remove(), 180);
  }, 3200);
}

function openConfirm(title, body, onConfirm) {
  $("confirm-title").textContent = title;
  $("confirm-body").textContent = body;
  pendingConfirmAction = onConfirm;
  $("confirm-dialog").showModal();
}

function setBusy(flag) {
  appState.busy = flag;
  document.querySelectorAll(".sim-btn, #topbar-next-day-btn").forEach((btn) => {
    btn.disabled = flag;
  });
}

function setActiveTab(tab) {
  appState.activeTab = tab;
  $("page-title").textContent = TAB_TITLES[tab] || "Прилавок";
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("is-active", panel.dataset.panel === tab);
  });
  closeMobileSidebar();

  if (tab === "inventory") refreshInventoryTable();
  if (tab === "ledger") refreshOperationsTable();
  if (tab === "adaptation" && appState.snapshot) {
    renderAdaptationCurvePanel(appState.snapshot);
  }
  if (tab === "overview" && appState.snapshot) {
    renderDailyChart($("daily-chart"), appState.snapshot.daily_series, appState.chartMode);
    worldCanvas?.setState(appState.snapshot, appState.selectedStoreId, Number($("qt-product").value) || null);
  }
}

function openMobileSidebar() {
  $("sidebar").classList.add("is-open");
  $("sidebar-backdrop").classList.add("is-open");
}

function closeMobileSidebar() {
  $("sidebar").classList.remove("is-open");
  $("sidebar-backdrop").classList.remove("is-open");
}

async function loadState() {
  try {
    const snap = await api.getState(appState.selectedStoreId);
    applySnapshot(snap);
  } catch (err) {
    showToast(err.message || "Не удалось загрузить данные", "error");
  }
}

function applySnapshot(snap) {
  appState.snapshot = snap;
  // Ensure selectedStoreId still points to an active store (or null)
  if (
    appState.selectedStoreId !== null &&
    !snap.active_stores.some((s) => s.id === appState.selectedStoreId)
  ) {
    appState.selectedStoreId = null;
  }

  renderShellAndKpis(snap);
  renderQuickTradeBar(snap);
  renderStageProgression(snap);
  renderOwnerWallet(snap);
  renderDailyChart($("daily-chart"), snap.daily_series, appState.chartMode);
  renderAdvisorPanel(snap.advice);
  renderReconciliationAndPnl(snap);
  renderAutomationTab(snap);
  renderAdaptationTab(snap);
  renderTransferPanel(snap);

  worldCanvas?.setState(snap, appState.selectedStoreId, Number($("qt-product").value) || null);

  // Refresh recent events + active table
  refreshRecentEvents();
  if (appState.activeTab === "inventory") refreshInventoryTable();
  if (appState.activeTab === "ledger") refreshOperationsTable();
}

function renderShellAndKpis(snap) {
  const st = snap.state;
  const sum = snap.summary;
  const rec = snap.reconciliation;

  $("sidebar-stage-meta").textContent = `День ${st.current_day} · ${snap.stage_info.title}`;
  $("topbar-day").textContent = `День ${st.current_day}`;
  $("nav-stock-count").textContent = formatNumber(snap.total_stock_units);
  $("nav-ops-count").textContent = formatNumber(sum.operations_count);
  $("nav-rules-count").textContent = String(snap.automation_rules.filter((r) => r.enabled).length);

  // Audit indicator in sidebar
  const dot = $("sidebar-audit-dot");
  dot.className = `status-dot ${rec.balanced ? "is-ok" : "is-err"}`;
  $("sidebar-audit-text").textContent = rec.balanced
    ? "Сверка: 0 ₽"
    : `Расхождение: ${formatMoney(rec.business_cash.diff)}`;

  // Global store selector
  const storeSel = $("global-store-select");
  const prevVal = appState.selectedStoreId === null ? "all" : String(appState.selectedStoreId);
  const opts = [];
  if (snap.active_stores.length > 1) {
    opts.push(`<option value="all">Вся сеть (${snap.active_stores.length} филиала)</option>`);
  }
  snap.active_stores.forEach((store) => {
    opts.push(`<option value="${store.id}">${escapeHtml(store.name)}</option>`);
  });
  storeSel.innerHTML = opts.join("");
  if (snap.active_stores.length > 1) {
    storeSel.value = prevVal;
  } else if (snap.active_stores[0]) {
    storeSel.value = String(snap.active_stores[0].id);
  }

  // Weather readout
  const w = snap.weather || { code: "sunny", title: "Ясный день", summary: "" };
  const weatherIcons = { sunny: "sun", cloudy: "cloud", rain: "rain", market_day: "flag" };
  $("weather-icon").innerHTML = iconSvg(weatherIcons[w.code] || "sun");
  $("weather-label").textContent = w.title;
  $("weather-readout").title = w.summary;

  // World header & capacity
  if (snap.state.stage === 3 && appState.selectedStoreId === null) {
    const totalUsed = snap.active_stores.reduce((a, s) => a + s.used_capacity, 0);
    const totalCap = snap.active_stores.reduce((a, s) => a + s.capacity, 0);
    $("world-title").textContent = "Торговая сеть · 3 филиала";
    $("world-subtitle").textContent = "Нажмите на любой филиал на схеме, чтобы открыть его витрину";
    $("world-capacity-label").textContent = `Склад сети: ${totalUsed} / ${totalCap} ед.`;
  } else {
    const active =
      snap.active_stores.find((s) => s.id === appState.selectedStoreId) || snap.active_stores[0];
    $("world-title").textContent = active ? active.name : "Торговая точка";
    $("world-subtitle").textContent =
      "Нажмите на полку на схеме, чтобы выбрать товар для быстрой закупки или продажи";
    $("world-capacity-label").textContent = active
      ? `Склад: ${active.used_capacity} / ${active.capacity} ед.`
      : "";
  }

  // Top 4 KPIs (numbers only, clean context comparison)
  $("kpi-business-cash").textContent = formatMoney(st.business_cash);
  $("kpi-business-meta").textContent = `Стартовый капитал: ${formatMoney(st.initial_capital)}`;

  $("kpi-owner-cash").textContent = formatMoney(st.owner_cash);
  $("kpi-owner-meta").textContent = `Выведено всего: ${formatMoney(sum.owner_withdrawals)}`;

  $("kpi-revenue").textContent = formatMoney(sum.revenue);
  $("kpi-revenue-meta").textContent = `Продано ${formatNumber(sum.units_sold)} ед. · упущено ${formatNumber(sum.units_stockout)} ед.`;

  const profitEl = $("kpi-profit");
  profitEl.textContent = formatSignedMoney(sum.operating_result);
  profitEl.className = `stat-value tabular ${sum.operating_result >= 0 ? "amount-pos" : "amount-neg"}`;
  $("kpi-profit-meta").textContent = `Закупки ${formatMoney(sum.supply_expense)} · аренда ${formatMoney(sum.rent_expense)}`;
}

function renderQuickTradeBar(snap) {
  const qtStore = $("qt-store");
  const prevStore = Number(qtStore.value) || appState.selectedStoreId || snap.active_stores[0]?.id;
  qtStore.innerHTML = snap.active_stores
    .map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`)
    .join("");
  if (snap.active_stores.some((s) => s.id === prevStore)) {
    qtStore.value = String(prevStore);
  }

  const targetStoreId = Number(qtStore.value);
  const storeItems = snap.inventory.filter((i) => i.store_id === targetStoreId);
  const qtProd = $("qt-product");
  const prevProd = Number(qtProd.value);
  qtProd.innerHTML = storeItems
    .map(
      (i) =>
        `<option value="${i.product_id}">${escapeHtml(i.product_name)} (${i.quantity} шт. · ${formatMoney(i.sale_price)})</option>`
    )
    .join("");
  if (storeItems.some((i) => i.product_id === prevProd)) {
    qtProd.value = String(prevProd);
  }

  updateQuickTradeCalc();
}

function updateQuickTradeCalc() {
  const snap = appState.snapshot;
  if (!snap) return;
  const storeId = Number($("qt-store").value);
  const productId = Number($("qt-product").value);
  const qty = Math.max(1, Number($("qt-qty").value) || 1);
  const item = snap.inventory.find((i) => i.store_id === storeId && i.product_id === productId);
  if (!item) {
    $("qt-calc").textContent = "";
    return;
  }
  const buyTotal = item.effective_purchase_price * qty;
  const sellTotal = item.sale_price * qty;
  $("qt-calc").textContent = `Остаток: ${item.quantity} шт. · Закупка ${qty} шт.: ${formatMoney(buyTotal)} · Продажа ${qty} шт.: ${formatMoney(sellTotal)}`;
  worldCanvas?.setState(snap, appState.selectedStoreId, productId);
}

function renderStageProgression(snap) {
  const prog = snap.progression;
  const stages = [
    { num: 1, name: "Ларёк", meta: "1 точка · 4 товара" },
    { num: 2, name: "Магазин", meta: "1 зал · 7 товаров" },
    { num: 3, name: "Сеть", meta: "3 филиала · 10 товаров" },
  ];

  $("stage-card-title").textContent = `Этап ${prog.current_stage} из 3: ${prog.title}`;
  $("stage-card-sub").textContent = prog.subtitle;

  $("stage-track").innerHTML = stages
    .map((s) => {
      const cls =
        s.num === prog.current_stage
          ? "is-current"
          : s.num < prog.current_stage
            ? "is-done"
            : "";
      return `
        <div class="stage-step ${cls}">
          <span class="stage-step-name">${s.name}</span>
          <span class="stage-step-meta">${s.meta}</span>
        </div>
      `;
    })
    .join("");

  const reqBox = $("stage-requirements");
  const upgradeBtn = $("btn-upgrade-stage");

  if (prog.is_max_stage) {
    reqBox.innerHTML = `
      <div class="req-row">
        <div class="req-label">Открыты все 3 филиала, сетевая скидка 10%, перемещение остатков и весь ассортимент.</div>
      </div>
    `;
    upgradeBtn.hidden = true;
    return;
  }

  upgradeBtn.hidden = false;
  const next = prog.next_stage;
  const checksHtml = next.checks
    .map((c) => {
      const ratio = Math.min(1, c.current / Math.max(1, c.required));
      const fmtCurr = c.unit === "₽" ? formatMoney(c.current) : `${formatNumber(c.current)} ${c.unit}`;
      const fmtReq = c.unit === "₽" ? formatMoney(c.required) : `${formatNumber(c.required)} ${c.unit}`;
      return `
        <div class="req-row">
          <div class="req-row-head">
            <span class="req-label">${escapeHtml(c.label)}</span>
            <span class="req-val mono ${c.met ? "is-met" : ""}">${fmtCurr} / ${fmtReq}</span>
          </div>
          <div class="progress-bar">
            <div class="progress-fill" style="transform: scaleX(${ratio.toFixed(3)})"></div>
          </div>
        </div>
      `;
    })
    .join("");

  const unlocksHtml = `
    <ul class="unlock-list">
      ${next.unlocks.map((u) => `<li>${escapeHtml(u)}</li>`).join("")}
    </ul>
  `;

  reqBox.innerHTML = checksHtml + unlocksHtml;
  upgradeBtn.disabled = !prog.can_upgrade;
  upgradeBtn.textContent = `Открыть «${next.target_title}» за ${formatMoney(next.upgrade_cost)}`;
}

function renderAdvisorPanel(advice) {
  if (!advice) return;
  $("advisor-summary").textContent = advice.summary_text || "";
  $("advisor-mode-label").textContent = advice.mode_label || "Локальный аналитик (SQLite)";

  const noticeEl = $("advisor-notice");
  if (advice.ai_notice) {
    noticeEl.hidden = false;
    noticeEl.textContent = advice.ai_notice;
  } else {
    noticeEl.hidden = true;
    noticeEl.textContent = "";
  }

  const list = $("advisor-list");
  const recs = advice.recommendations || [];
  if (!recs.length) {
    list.innerHTML = '<div class="empty-state">Критичных отклонений нет — торговля идёт ровно</div>';
    return;
  }

  list.innerHTML = recs
    .slice(0, 3)
    .map((r) => {
      let actionHtml = "";
      if (r.action) {
        const payload = escapeHtml(JSON.stringify(r.action));
        actionHtml = `<div><button type="button" class="btn btn-secondary btn-sm" data-advisor-action="${payload}">${escapeHtml(r.action.label)}</button></div>`;
      }
      return `
        <article class="advisor-item">
          <div>
            <div class="advisor-item-head">
              <span class="advisor-dot sev-${escapeHtml(r.severity || "info")}"></span>
              <span>${escapeHtml(r.title)}</span>
            </div>
            <p class="advisor-item-body">${escapeHtml(r.body)}</p>
          </div>
          ${actionHtml}
        </article>
      `;
    })
    .join("");
}

function renderOwnerWallet(snap) {
  const sum = snap.summary;
  $("owner-footnote").textContent = `Выведено всего: ${formatMoney(sum.owner_withdrawals)} · Внесено обратно: ${formatMoney(sum.owner_investments)}`;
}

async function refreshRecentEvents() {
  try {
    const data = await api.getOperations({
      store_id: appState.selectedStoreId,
      page: 1,
      page_size: 5,
    });
    const list = $("recent-events-list");
    if (!data.items.length) {
      list.innerHTML = '<div class="empty-state">Операций пока нет</div>';
      return;
    }
    list.innerHTML = data.items
      .slice(0, 5)
      .map((op) => {
        const meta = OP_TYPE_META[op.op_type] || { label: op.op_type, cls: "type-supply" };
        const amtClass =
          op.amount > 0 ? "amount-pos" : op.amount < 0 ? "amount-neg" : "amount-muted";
        const amtText =
          op.op_type === "stockout"
            ? `−${op.quantity} шт. спроса`
            : op.amount !== 0
              ? formatSignedMoney(op.amount)
              : `${op.quantity} шт.`;
        const src = SOURCE_LABELS[op.source] || op.source;
        return `
          <div class="event-row">
            <div>
              <div class="event-desc">${escapeHtml(op.note || meta.label)}</div>
              <div class="event-meta">День ${op.day} · ${escapeHtml(op.store_name || "Бизнес")} · ${src}</div>
            </div>
            <div class="event-amount mono ${amtClass}">${amtText}</div>
          </div>
        `;
      })
      .join("");
  } catch {
    // Non-fatal
  }
}

async function refreshInventoryTable() {
  if (!appState.snapshot) return;

  // Populate category filter dynamically
  const catSel = $("inv-category");
  const currCat = appState.invFilters.category;
  catSel.innerHTML =
    '<option value="all">Все категории</option>' +
    appState.snapshot.categories
      .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
      .join("");
  catSel.value = currCat;

  try {
    const data = await api.getInventory({
      store_id: appState.selectedStoreId,
      ...appState.invFilters,
    });
    const tbody = $("inventory-tbody");
    if (!data.items.length) {
      tbody.innerHTML =
        '<tr><td colspan="8" class="empty-state">По текущему фильтру товары не найдены</td></tr>';
      return;
    }

    tbody.innerHTML = data.items
      .map((item) => {
        const dotCls =
          item.quantity === 0 ? "stock-empty" : item.quantity <= 8 ? "stock-low" : "stock-ok";
        const multDelta =
          item.last_delta > 0.005
            ? `<div class="cell-sub amount-pos">+${item.last_delta.toFixed(2)}</div>`
            : item.last_delta < -0.005
              ? `<div class="cell-sub amount-neg">${item.last_delta.toFixed(2)}</div>`
              : '<div class="cell-sub">базовый</div>';
        return `
          <tr>
            <td>
              <div class="cell-primary">${escapeHtml(item.product_name)}</div>
              <div class="cell-sub mono">${escapeHtml(item.sku)} · ${escapeHtml(item.category)}</div>
            </td>
            <td>${escapeHtml(item.store_name)}</td>
            <td class="num mono">
              <span class="stock-indicator">
                <span class="stock-dot ${dotCls}"></span>
                <span>${item.quantity} шт.</span>
              </span>
            </td>
            <td class="num mono">${formatMoney(item.effective_purchase_price)}</td>
            <td class="num">
              <div class="price-edit-wrap">
                <input type="number" class="input-control price-input mono"
                       data-price-store="${item.store_id}" data-price-product="${item.product_id}"
                       value="${item.sale_price}" min="10" aria-label="Цена продажи">
                <button type="button" class="btn btn-ghost btn-sm"
                        data-save-price="${item.store_id}:${item.product_id}">Ок</button>
              </div>
            </td>
            <td class="num mono">
              <div>${formatMoney(item.unit_margin)}</div>
              <div class="cell-sub">${Math.round(Number(item.margin_pct))}%</div>
            </td>
            <td class="num mono">
              <div>${formatMultiplier(item.demand_multiplier)}</div>
              ${multDelta}
            </td>
            <td class="num">
              <div class="row-actions">
                <button type="button" class="btn btn-secondary btn-sm"
                        data-quick-supply="${item.store_id}:${item.product_id}:10">+10</button>
                <button type="button" class="btn btn-primary btn-sm"
                        data-quick-sale="${item.store_id}:${item.product_id}:1"
                        ${item.quantity === 0 ? "disabled" : ""}>−1</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderTransferPanel(snap) {
  const panel = $("transfer-panel");
  if (snap.state.stage < 3 || snap.active_stores.length < 2) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const storeOpts = snap.active_stores
    .map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`)
    .join("");
  $("tr-from").innerHTML = storeOpts;
  $("tr-to").innerHTML = storeOpts;
  if (snap.active_stores.length >= 2) {
    $("tr-to").value = String(snap.active_stores[1].id);
  }
  const uniqueProds = [];
  const seen = new Set();
  for (const it of snap.inventory) {
    if (!seen.has(it.product_id)) {
      seen.add(it.product_id);
      uniqueProds.push(it);
    }
  }
  $("tr-product").innerHTML = uniqueProds
    .map((p) => `<option value="${p.product_id}">${escapeHtml(p.product_name)}</option>`)
    .join("");
}

function renderReconciliationAndPnl(snap) {
  const rec = snap.reconciliation;
  const sum = snap.summary;

  $("reconcile-formula").textContent =
    `Проверено записей в журнале: ${formatNumber(rec.total_operations_checked)} · статус: ${rec.balanced ? "все итоги сходятся" : "обнаружено расхождение"}`;

  const statusTag = (ok) =>
    ok
      ? '<span class="type-label type-sale">Сходится · 0</span>'
      : '<span class="type-label type-stockout">Расхождение</span>';

  $("reconcile-metrics").innerHTML = `
    <div class="reconcile-row">
      <div>
        <div class="cell-primary">Касса магазина</div>
        <div class="cell-sub mono">Старт ${formatMoney(rec.business_cash.initial_capital)} + поток ${formatSignedMoney(rec.business_cash.ledger_net_flow)} = ${formatMoney(rec.business_cash.expected)}</div>
      </div>
      <div class="mono">${formatMoney(rec.business_cash.actual)} ${statusTag(rec.business_cash.ok)}</div>
    </div>
    <div class="reconcile-row">
      <div>
        <div class="cell-primary">Личные деньги владельца</div>
        <div class="cell-sub mono">По журналу: ${formatMoney(rec.owner_cash.expected)}</div>
      </div>
      <div class="mono">${formatMoney(rec.owner_cash.actual)} ${statusTag(rec.owner_cash.ok)}</div>
    </div>
    <div class="reconcile-row">
      <div>
        <div class="cell-primary">Складские остатки по всем SKU</div>
        <div class="cell-sub mono">Проверено позиций: ${rec.stock_checks.length} · расхождений: ${rec.stock_mismatches}</div>
      </div>
      <div>${statusTag(rec.stock_mismatches === 0)}</div>
    </div>
  `;

  $("sku-audit-tbody").innerHTML = rec.stock_checks
    .map(
      (c) => `
      <tr>
        <td>${escapeHtml(c.store_name)}</td>
        <td>${escapeHtml(c.product_name)} <span class="cell-sub mono">${escapeHtml(c.sku)}</span></td>
        <td class="num mono">${c.expected_qty} шт.</td>
        <td class="num mono">${c.actual_qty} шт.</td>
        <td class="num mono ${c.ok ? "amount-pos" : "amount-neg"}">${c.diff === 0 ? "0" : c.diff}</td>
      </tr>
    `
    )
    .join("");

  $("pnl-list").innerHTML = `
    <div class="pnl-row">
      <span>Выручка от продаж</span>
      <span class="mono amount-pos">${formatSignedMoney(sum.revenue)}</span>
    </div>
    <div class="pnl-row">
      <span>Закупки товаров (поставки)</span>
      <span class="mono amount-neg">${formatSignedMoney(-sum.supply_expense)}</span>
    </div>
    <div class="pnl-row">
      <span>Аренда торговых точек</span>
      <span class="mono amount-neg">${formatSignedMoney(-sum.rent_expense)}</span>
    </div>
    <div class="pnl-row is-total">
      <span>Операционный результат</span>
      <span class="mono ${sum.operating_result >= 0 ? "amount-pos" : "amount-neg"}">${formatSignedMoney(sum.operating_result)}</span>
    </div>
    <div class="pnl-row">
      <span>Капитальные расходы (расширение сети)</span>
      <span class="mono amount-muted">${formatSignedMoney(-sum.expansion_expense)}</span>
    </div>
    <div class="pnl-row">
      <span>Выведено владельцу (отдельно от расходов)</span>
      <span class="mono amount-warn">${formatMoney(sum.owner_withdrawals)}</span>
    </div>
    <div class="pnl-note">${escapeHtml(sum.formula_note)}</div>
  `;
}

async function refreshOperationsTable() {
  try {
    const queryParams = {
      store_id: appState.selectedStoreId,
      ...appState.opsFilters,
    };
    $("ops-export-csv").href = api.operationsCsvUrl(queryParams);
    const data = await api.getOperations(queryParams);
    appState.opsData = data;
    const ft = data.filtered_totals;
    const pg = data.pagination;

    $("ops-filtered-summary").innerHTML = `
      <span>Найдено записей: <strong class="mono">${formatNumber(pg.total_rows)}</strong></span>
      <span>Выручка в выборке: <strong class="mono">${formatMoney(ft.revenue)}</strong></span>
      <span>Опер. расходы: <strong class="mono">${formatMoney(ft.operating_expense)}</strong></span>
      <span>Движение кассы: <strong class="mono">${formatSignedMoney(ft.cash_net)}</strong></span>
      <span>Движение остатков: <strong class="mono">${ft.stock_net >= 0 ? "+" : ""}${formatNumber(ft.stock_net)} шт.</strong></span>
    `;

    const tbody = $("operations-tbody");
    if (!data.items.length) {
      tbody.innerHTML =
        '<tr><td colspan="10" class="empty-state">Операций по заданным фильтрам нет</td></tr>';
    } else {
      tbody.innerHTML = data.items
        .map((op) => {
          const meta = OP_TYPE_META[op.op_type] || { label: op.op_type, cls: "type-supply" };
          const stockCell =
            op.stock_before !== null && op.stock_after !== null
              ? `${op.stock_before} → ${op.stock_after}`
              : "—";
          const amtCls =
            op.amount > 0 ? "amount-pos" : op.amount < 0 ? "amount-neg" : "amount-muted";
          const amtText = op.amount !== 0 ? formatSignedMoney(op.amount) : "0 ₽";
          return `
            <tr>
              <td class="num mono">#${op.id}</td>
              <td class="num mono">${op.day}</td>
              <td><span class="type-label ${meta.cls}">${meta.label}</span></td>
              <td>${escapeHtml(op.store_name || "Весь бизнес")}</td>
              <td>
                <div class="cell-primary">${escapeHtml(op.product_name || meta.label)}</div>
                <div class="cell-sub">${escapeHtml(op.note)}</div>
              </td>
              <td class="num mono">${op.quantity > 0 ? `${op.quantity} шт.` : "—"}</td>
              <td class="num mono">${stockCell}</td>
              <td class="num mono ${amtCls}">${amtText}</td>
              <td class="num mono">${formatMoney(op.cash_after)}</td>
              <td>${escapeHtml(SOURCE_LABELS[op.source] || op.source)}</td>
            </tr>
          `;
        })
        .join("");
    }

    $("ops-pagination-info").textContent =
      `Страница ${pg.page} из ${pg.total_pages} · всего записей: ${formatNumber(pg.total_rows)}`;
    $("ops-prev-btn").disabled = pg.page <= 1;
    $("ops-next-btn").disabled = pg.page >= pg.total_pages;
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderAutomationTab(snap) {
  const maxRules = snap.stage_info.max_rules;
  $("rules-limit-subtitle").textContent =
    `Активно правил: ${snap.automation_rules.filter((r) => r.enabled).length} · всего ${snap.automation_rules.length} из ${maxRules} доступных на этапе «${snap.stage_info.title}»`;

  // Populate form selects
  const storeSel = $("rule-store");
  const prevSt = storeSel.value;
  storeSel.innerHTML =
    '<option value="">Все открытые точки</option>' +
    snap.active_stores
      .map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`)
      .join("");
  if (prevSt) storeSel.value = prevSt;

  const prodSel = $("rule-product");
  const prevPr = prodSel.value;
  const seen = new Set();
  const prods = [];
  for (const i of snap.inventory) {
    if (!seen.has(i.product_id)) {
      seen.add(i.product_id);
      prods.push(i);
    }
  }
  prodSel.innerHTML =
    '<option value="">Все доступные товары</option>' +
    prods.map((p) => `<option value="${p.product_id}">${escapeHtml(p.product_name)}</option>`).join("");
  if (prevPr) prodSel.value = prevPr;

  const rulesList = $("rules-list");
  if (!snap.automation_rules.length) {
    rulesList.innerHTML =
      '<div class="empty-state">Правил автоматизации пока нет. Создайте первое правило выше.</div>';
  } else {
    rulesList.innerHTML = snap.automation_rules
      .map((r) => {
        const scopeStore = r.store_name || "Все точки";
        const scopeProd = r.product_name || "Все товары";
        const triggerMeta = r.trigger_count
          ? `Срабатывало ${r.trigger_count} раз (посл. день ${r.last_triggered_day})`
          : "Ещё не срабатывало";
        const conditionText =
          r.rule_type === "days_of_cover"
            ? `по дням запаса: если &le; <span class="mono">${r.threshold}</span> дн., пополнить до <span class="mono">${r.order_qty}</span> дн. (адаптивный спрос)`
            : `по порогу: если остаток &le; <span class="mono">${r.threshold}</span> шт., заказать <span class="mono">${r.order_qty}</span> шт.`;
        return `
          <div class="rule-item ${r.enabled ? "" : "is-disabled"}">
            <div>
              <div class="rule-title">${escapeHtml(r.name)}</div>
              <div class="rule-meta">
                ${escapeHtml(scopeStore)} · ${escapeHtml(scopeProd)} · ${conditionText}
              </div>
              <div class="rule-meta">${triggerMeta}</div>
            </div>
            <div class="rule-actions">
              <label class="switch-toggle" title="Включить или выключить правило">
                <input type="checkbox" data-toggle-rule="${r.id}" ${r.enabled ? "checked" : ""}>
                <span class="switch-track"></span>
              </label>
              <button type="button" class="icon-btn" data-delete-rule="${r.id}" aria-label="Удалить правило">
                ${iconSvg("trash")}
              </button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  const logsBox = $("automation-logs-list");
  if (!snap.automation_logs.length) {
    logsBox.innerHTML =
      '<div class="empty-state">Журнал пуст. Срабатывания появятся после продаж или симуляции дней.</div>';
  } else {
    logsBox.innerHTML = snap.automation_logs
      .map((l) => {
        const badgeCls =
          l.status === "executed"
            ? "type-sale"
            : l.status === "skipped_funds"
              ? "type-stockout"
              : "type-owner";
        const badgeLabel =
          l.status === "executed"
            ? "Выполнено"
            : l.status === "skipped_funds"
              ? "Нет денег"
              : "Нет места";
        return `
          <div class="log-entry">
            <div class="log-entry-head">
              <span class="cell-primary">${escapeHtml(l.rule_name)}</span>
              <span class="type-label ${badgeCls}">${badgeLabel}</span>
            </div>
            <div>${escapeHtml(l.message)}</div>
            <div class="log-entry-meta mono">День ${l.day} · ${escapeHtml(l.store_name)} · остаток ${l.stock_before} → ${l.stock_after}</div>
          </div>
        `;
      })
      .join("");
  }
}

function renderAdaptationTab(snap) {
  const adapt = snap.adaptation;
  const d = adapt.defaults;

  $("adaptation-spec-grid").innerHTML = `
    <div class="spec-cell">
      <span class="spec-label">Стартовый множитель</span>
      <span class="spec-value mono">×${d.initial_multiplier.toFixed(2)}</span>
    </div>
    <div class="spec-cell">
      <span class="spec-label">Допустимый диапазон</span>
      <span class="spec-value mono">от ×${d.min_multiplier.toFixed(2)} до ×${d.max_multiplier.toFixed(2)}</span>
    </div>
    <div class="spec-cell">
      <span class="spec-label">Сглаживание продаж (EWMA)</span>
      <span class="spec-value mono">α = ${d.ewma_alpha}</span>
    </div>
    <div class="spec-cell">
      <span class="spec-label">Макс. шаг за день</span>
      <span class="spec-value mono">±${d.max_daily_delta.toFixed(2)}</span>
    </div>
  `;

  const tbody = $("adaptation-tbody");
  tbody.innerHTML = adapt.items
    .map((it) => {
      const mCls =
        it.demand_multiplier > 1.03
          ? "amount-pos"
          : it.demand_multiplier < 0.97
            ? "amount-neg"
            : "";
      return `
        <tr>
          <td>
            <div class="cell-primary">${escapeHtml(it.product_name)}</div>
            <div class="cell-sub mono">${escapeHtml(it.sku)}</div>
          </td>
          <td>${escapeHtml(it.store_name)}</td>
          <td class="num mono">${it.base_demand.toFixed(1)}</td>
          <td class="num mono">${it.ewma_sales.toFixed(1)}</td>
          <td class="num mono ${it.cumulative_stockouts > 0 ? "amount-warn" : ""}">${it.cumulative_stockouts} шт.</td>
          <td class="num mono ${mCls}">${formatMultiplier(it.demand_multiplier)}</td>
          <td class="num mono">${it.expected_next_day.toFixed(1)} шт.</td>
          <td class="cell-sub">${escapeHtml(it.last_reason)}</td>
        </tr>
      `;
    })
    .join("");

  renderAdaptationCurvePanel(snap);

  const histBox = $("adaptation-history-list");
  if (!adapt.history.length) {
    histBox.innerHTML =
      '<div class="empty-state">Пересчётов пока не было. Запустите симуляцию 1–7 дней, чтобы увидеть влияние продаж, цены и дефицита на спрос.</div>';
  } else {
    histBox.innerHTML = adapt.history
      .slice(0, 24)
      .map((h) => {
        const diff = h.new_multiplier - h.old_multiplier;
        const cls = diff > 0.001 ? "amount-pos" : diff < -0.001 ? "amount-neg" : "amount-muted";
        return `
          <div class="log-entry">
            <div class="log-entry-head">
              <span class="cell-primary">${escapeHtml(h.product_name)} · ${escapeHtml(h.store_name)}</span>
              <span class="mono ${cls}">×${Number(h.old_multiplier).toFixed(2)} → ×${Number(h.new_multiplier).toFixed(2)}</span>
            </div>
            <div class="log-entry-meta">${escapeHtml(h.explanation)}</div>
          </div>
        `;
      })
      .join("");
  }
}

function renderAdaptationCurvePanel(snap) {
  const adapt = snap.adaptation;
  const series = adapt.series || [];
  const sel = $("adaptation-curve-select");
  if (!series.length) {
    sel.innerHTML = '<option value="">Нет накопленных точек</option>';
    renderAdaptationCurve($("adaptation-chart"), null);
    return;
  }

  sel.innerHTML = series
    .map(
      (s) =>
        `<option value="${escapeHtml(s.key)}">${escapeHtml(s.product_name)} · ${escapeHtml(s.store_name)}</option>`
    )
    .join("");

  if (!appState.selectedCurveKey || !series.some((s) => s.key === appState.selectedCurveKey)) {
    appState.selectedCurveKey = series[0].key;
  }
  sel.value = appState.selectedCurveKey;
  const activeSeries = series.find((s) => s.key === appState.selectedCurveKey) || series[0];
  renderAdaptationCurve($("adaptation-chart"), activeSeries, {
    min: adapt.defaults.min_multiplier,
    max: adapt.defaults.max_multiplier,
  });
}

/* Action Handlers */

async function handleSupply(storeId, productId, quantity) {
  try {
    const res = await api.supply({ store_id: storeId, product_id: productId, quantity });
    applySnapshot(res.snapshot);
    const r = res.result;
    sound.playSupply();
    worldCanvas?.triggerSupply(r.product_id, r.quantity, false);
    showToast(
      `Принята поставка «${r.product_name}» (${r.quantity} шт.): остаток ${r.stock_before} → ${r.stock_after}, касса ${formatSignedMoney(r.amount)}`,
      "success"
    );
  } catch (err) {
    sound.playError();
    showToast(err.message, "error");
  }
}

async function handleSale(storeId, productId, quantity) {
  try {
    const res = await api.sale({ store_id: storeId, product_id: productId, quantity });
    applySnapshot(res.snapshot);
    const r = res.result;
    sound.playSale();
    worldCanvas?.triggerSale(r.product_id, r.amount);
    showToast(
      `Продано «${r.product_name}» (${r.quantity} шт.): остаток ${r.stock_before} → ${r.stock_after}, касса ${formatSignedMoney(r.amount)}`,
      "success"
    );
    for (const ev of res.automation_events || []) {
      if (ev.status === "executed") {
        worldCanvas?.triggerSupply(ev.product_id, ev.ordered_qty, true);
        showToast(`Автоматизация «${ev.rule_name}»: ${ev.message}`, "info");
      } else {
        showToast(`Автоматизация «${ev.rule_name}»: ${ev.message}`, "warning");
      }
    }
  } catch (err) {
    sound.playError();
    if (err.code === "out_of_stock") {
      worldCanvas?.triggerStockout(productId);
    }
    showToast(err.message, "error");
  }
}

function stopLiveMode() {
  if (appState.liveTimer) {
    clearInterval(appState.liveTimer);
    appState.liveTimer = null;
  }
  appState.liveRunning = false;
  const btn = $("btn-live-mode");
  if (btn) {
    btn.classList.remove("btn-live-active");
    btn.setAttribute("aria-pressed", "false");
    $("live-mode-icon").innerHTML = iconSvg("play");
    $("live-mode-label").textContent = "Живой поток";
  }
}

function toggleLiveMode() {
  if (appState.liveRunning) {
    stopLiveMode();
    showToast("Живой поток покупателей поставлен на паузу", "info");
    return;
  }
  appState.liveRunning = true;
  const btn = $("btn-live-mode");
  btn.classList.add("btn-live-active");
  btn.setAttribute("aria-pressed", "true");
  $("live-mode-icon").innerHTML = iconSvg("pause");
  $("live-mode-label").textContent = "Пауза потока";
  showToast("Живой поток включён: покупатели приходят каждые 2 секунды", "info");

  const runOneTick = async () => {
    if (!appState.liveRunning || appState.busy) return;
    try {
      const res = await api.tick(appState.selectedStoreId);
      applySnapshot(res.snapshot);
      const ev = res.event;
      if (ev.outcome === "sale" || ev.outcome === "partial") {
        sound.playSale();
        worldCanvas?.triggerSale(ev.product_id, ev.amount);
      } else {
        worldCanvas?.triggerStockout(ev.product_id);
      }
      for (const aev of ev.automation_events || []) {
        if (aev.status === "executed") {
          sound.playSupply();
          worldCanvas?.triggerSupply(aev.product_id, aev.ordered_qty, true);
        }
      }
    } catch {
      stopLiveMode();
    }
  };

  runOneTick();
  appState.liveTimer = setInterval(runOneTick, 2200);
}

async function handleSimulate(days) {
  if (appState.busy) return;
  setBusy(true);
  try {
    const res = await api.simulate(days);
    applySnapshot(res.snapshot);
    const rep = res.report;
    worldCanvas?.triggerSimulationBurst(rep);
    const parts = [
      `Симуляция ${rep.simulated_days} дн. (дни ${rep.from_day}–${rep.to_day})`,
      `продаж: ${rep.sales_operations_created} (${rep.units_sold} шт.)`,
      `выручка: ${formatMoney(rep.revenue)}`,
    ];
    if (rep.automation_executed > 0) parts.push(`автозаказов: ${rep.automation_executed}`);
    if (rep.stockouts > 0) parts.push(`упущено спроса: ${rep.stockouts} шт.`);
    showToast(parts.join(" · "), rep.stockouts > 0 ? "warning" : "success");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

function bindEvents() {
  // Navigation tabs
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.jumpTab));
  });
  $("sidebar-audit-btn").addEventListener("click", () => setActiveTab("ledger"));

  // Mobile sidebar drawer
  $("mobile-nav-open").innerHTML = iconSvg("menu");
  $("mobile-nav-close").innerHTML = iconSvg("close");
  $("mobile-nav-open").addEventListener("click", openMobileSidebar);
  $("mobile-nav-close").addEventListener("click", closeMobileSidebar);
  $("sidebar-backdrop").addEventListener("click", closeMobileSidebar);

  // Global store selector
  $("global-store-select").addEventListener("change", (e) => {
    const val = e.target.value;
    appState.selectedStoreId = val === "all" ? null : Number(val);
    appState.opsFilters.page = 1;
    loadState();
  });

  // Simulation buttons
  document.querySelectorAll("[data-sim-days]").forEach((btn) => {
    btn.addEventListener("click", () => handleSimulate(Number(btn.dataset.simDays)));
  });
  $("topbar-next-day-btn").addEventListener("click", () => handleSimulate(1));

  // Quick trade bar
  $("qt-store").addEventListener("change", () => {
    if (appState.snapshot) renderQuickTradeBar(appState.snapshot);
  });
  $("qt-product").addEventListener("change", updateQuickTradeCalc);
  $("qt-qty").addEventListener("input", updateQuickTradeCalc);

  $("qt-supply-btn").addEventListener("click", () => {
    handleSupply(Number($("qt-store").value), Number($("qt-product").value), Number($("qt-qty").value));
  });
  $("qt-sale-btn").addEventListener("click", () => {
    handleSale(Number($("qt-store").value), Number($("qt-product").value), Number($("qt-qty").value));
  });

  // Stage upgrade
  $("btn-upgrade-stage").addEventListener("click", async () => {
    try {
      const res = await api.upgradeStage();
      applySnapshot(res.snapshot);
      sound.playUpgrade();
      showToast(
        `Бизнес расширен до этапа «${res.result.title}» · инвестировано ${formatMoney(res.result.cost)}`,
        "success"
      );
    } catch (err) {
      sound.playError();
      showToast(err.message, "error");
    }
  });

  // Sound toggle & Live Trade Mode
  const soundBtn = $("btn-sound-toggle");
  soundBtn.innerHTML = iconSvg("volume-off");
  soundBtn.addEventListener("click", () => {
    const on = sound.toggle();
    soundBtn.innerHTML = iconSvg(on ? "volume-on" : "volume-off");
    soundBtn.setAttribute("aria-pressed", String(on));
    soundBtn.title = on ? "Звуковые эффекты (вкл.)" : "Звуковые эффекты (выкл.)";
  });

  $("live-mode-icon").innerHTML = iconSvg("play");
  $("btn-live-mode").addEventListener("click", toggleLiveMode);

  // Dual-mode chart toggle
  document.querySelectorAll("[data-chart-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      appState.chartMode = btn.dataset.chartMode;
      document.querySelectorAll("[data-chart-mode]").forEach((b) => {
        const active = b.dataset.chartMode === appState.chartMode;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });
      $("chart-subtitle").textContent =
        appState.chartMode === "cash"
          ? "Остаток денег магазина на конец каждого игрового дня"
          : "Выручка и операционные расходы по закрытым дням";
      if (appState.snapshot) {
        renderDailyChart($("daily-chart"), appState.snapshot.daily_series, appState.chartMode);
      }
    });
  });

  // Advisor: Gemini API button & one-click recommendation actions
  $("btn-advisor-ai").addEventListener("click", async () => {
    const btn = $("btn-advisor-ai");
    btn.disabled = true;
    try {
      const res = await api.advisor(true);
      renderAdvisorPanel(res.advice);
      showToast(
        res.advice.mode === "gemini"
          ? `Получен ИИ-разбор от ${res.advice.mode_label}`
          : "Показан локальный аналитический разбор по SQLite",
        "info"
      );
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("advisor-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-advisor-action]");
    if (!btn) return;
    let action = null;
    try {
      action = JSON.parse(btn.dataset.advisorAction);
    } catch {
      return;
    }
    if (action.type === "supply") {
      await handleSupply(action.store_id, action.product_id, action.quantity);
    } else if (action.type === "price") {
      try {
        const res = await api.updatePrice({
          store_id: action.store_id,
          product_id: action.product_id,
          sale_price: action.sale_price,
        });
        applySnapshot(res.snapshot);
        showToast(`Цена обновлена до ${formatMoney(action.sale_price)}`, "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    } else if (action.type === "upgrade") {
      $("btn-upgrade-stage").click();
    } else if (action.type === "tab" && action.tab) {
      setActiveTab(action.tab);
    }
  });

  // Adaptation curve selector
  $("adaptation-curve-select").addEventListener("change", (e) => {
    appState.selectedCurveKey = e.target.value;
    if (appState.snapshot) renderAdaptationCurvePanel(appState.snapshot);
  });

  // Rule type label toggle
  $("rule-type").addEventListener("change", (e) => {
    const isCover = e.target.value === "days_of_cover";
    $("rule-threshold-label").textContent = isCover ? "Если запаса ≤ (дней)" : "Если остаток ≤ (шт.)";
    $("rule-qty-label").textContent = isCover ? "Пополнить до (дней)" : "Заказать партию (шт.)";
    $("rule-threshold").value = isCover ? "1" : "8";
    $("rule-qty").value = isCover ? "3" : "18";
  });

  // Owner wallet withdraw & invest
  $("btn-owner-withdraw").addEventListener("click", async () => {
    const amt = Number($("owner-amount-input").value);
    try {
      const res = await api.ownerWithdraw(amt);
      applySnapshot(res.snapshot);
      showToast(
        `Переведено в личный кошелёк: ${formatMoney(res.result.amount)} · касса магазина: ${formatMoney(res.result.business_cash)}`,
        "info"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btn-owner-invest").addEventListener("click", async () => {
    const amt = Number($("owner-amount-input").value);
    try {
      const res = await api.ownerInvest(amt);
      applySnapshot(res.snapshot);
      showToast(
        `Внесено в кассу магазина: ${formatMoney(res.result.amount)} · касса магазина: ${formatMoney(res.result.business_cash)}`,
        "success"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Inventory table filters & delegated actions
  let invDebounce = null;
  $("inv-search").addEventListener("input", (e) => {
    appState.invFilters.search = e.target.value;
    clearTimeout(invDebounce);
    invDebounce = setTimeout(refreshInventoryTable, 180);
  });
  $("inv-category").addEventListener("change", (e) => {
    appState.invFilters.category = e.target.value;
    refreshInventoryTable();
  });
  $("inv-stock-filter").addEventListener("change", (e) => {
    appState.invFilters.stock_filter = e.target.value;
    refreshInventoryTable();
  });
  $("inv-sort").addEventListener("change", (e) => {
    appState.invFilters.sort_by = e.target.value;
    refreshInventoryTable();
  });

  $("inventory-tbody").addEventListener("click", async (e) => {
    const supBtn = e.target.closest("[data-quick-supply]");
    if (supBtn) {
      const [sId, pId, qty] = supBtn.dataset.quickSupply.split(":").map(Number);
      await handleSupply(sId, pId, qty);
      return;
    }
    const saleBtn = e.target.closest("[data-quick-sale]");
    if (saleBtn) {
      const [sId, pId, qty] = saleBtn.dataset.quickSale.split(":").map(Number);
      await handleSale(sId, pId, qty);
      return;
    }
    const priceBtn = e.target.closest("[data-save-price]");
    if (priceBtn) {
      const [sId, pId] = priceBtn.dataset.savePrice.split(":").map(Number);
      const input = document.querySelector(
        `[data-price-store="${sId}"][data-price-product="${pId}"]`
      );
      if (!input) return;
      try {
        const res = await api.updatePrice({
          store_id: sId,
          product_id: pId,
          sale_price: Number(input.value),
        });
        applySnapshot(res.snapshot);
        showToast(
          `Цена обновлена: ${formatMoney(res.result.old_price)} → ${formatMoney(res.result.new_price)}`,
          "success"
        );
      } catch (err) {
        showToast(err.message, "error");
      }
    }
  });

  // Stage 3 inter-branch stock transfer
  $("transfer-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api.transfer({
        from_store_id: Number($("tr-from").value),
        to_store_id: Number($("tr-to").value),
        product_id: Number($("tr-product").value),
        quantity: Number($("tr-qty").value),
      });
      applySnapshot(res.snapshot);
      showToast(
        `Перемещено ${res.result.quantity} шт. «${res.result.product_name}»: ${res.result.from_store} → ${res.result.to_store}`,
        "success"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Ledger filters & pagination
  let opsDebounce = null;
  $("ops-search").addEventListener("input", (e) => {
    appState.opsFilters.search = e.target.value;
    appState.opsFilters.page = 1;
    clearTimeout(opsDebounce);
    opsDebounce = setTimeout(refreshOperationsTable, 180);
  });
  $("ops-type").addEventListener("change", (e) => {
    appState.opsFilters.op_type = e.target.value;
    appState.opsFilters.page = 1;
    refreshOperationsTable();
  });
  $("ops-source").addEventListener("change", (e) => {
    appState.opsFilters.source = e.target.value;
    appState.opsFilters.page = 1;
    refreshOperationsTable();
  });
  $("ops-day-from").addEventListener("change", (e) => {
    appState.opsFilters.day_from = e.target.value;
    appState.opsFilters.page = 1;
    refreshOperationsTable();
  });
  $("ops-day-to").addEventListener("change", (e) => {
    appState.opsFilters.day_to = e.target.value;
    appState.opsFilters.page = 1;
    refreshOperationsTable();
  });
  $("ops-reset-filters").addEventListener("click", () => {
    appState.opsFilters = {
      search: "",
      op_type: "all",
      source: "all",
      day_from: "",
      day_to: "",
      page: 1,
      page_size: 25,
    };
    $("ops-search").value = "";
    $("ops-type").value = "all";
    $("ops-source").value = "all";
    $("ops-day-from").value = "";
    $("ops-day-to").value = "";
    refreshOperationsTable();
  });
  $("ops-prev-btn").addEventListener("click", () => {
    if (appState.opsFilters.page > 1) {
      appState.opsFilters.page -= 1;
      refreshOperationsTable();
    }
  });
  $("ops-next-btn").addEventListener("click", () => {
    if (appState.opsData && appState.opsFilters.page < appState.opsData.pagination.total_pages) {
      appState.opsFilters.page += 1;
      refreshOperationsTable();
    }
  });

  $("btn-run-reconcile").addEventListener("click", async () => {
    try {
      const rec = await api.reconcile();
      if (appState.snapshot) {
        appState.snapshot.reconciliation = rec;
        renderReconciliationAndPnl(appState.snapshot);
      }
      showToast(
        rec.balanced
          ? `Сверка подтверждена по ${formatNumber(rec.total_operations_checked)} операциям: расхождений нет`
          : "Обнаружено расхождение в итогах",
        rec.balanced ? "success" : "error"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Automation CRUD & run
  $("rule-create-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api.createRule({
        name: $("rule-name").value,
        store_id: $("rule-store").value ? Number($("rule-store").value) : null,
        product_id: $("rule-product").value ? Number($("rule-product").value) : null,
        rule_type: $("rule-type").value,
        threshold: Number($("rule-threshold").value),
        order_qty: Number($("rule-qty").value),
        enabled: true,
      });
      $("rule-name").value = "";
      applySnapshot(res.snapshot);
      showToast(`Добавлено правило «${res.rule.name}»`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btn-run-automation").addEventListener("click", async () => {
    try {
      const res = await api.runAutomation();
      applySnapshot(res.snapshot);
      if (!res.events.length) {
        showToast("Все остатки выше порогов — заказы не потребовались", "info");
      } else {
        const execCount = res.events.filter((ev) => ev.status === "executed").length;
        const skipCount = res.events.length - execCount;
        showToast(
          `Проверка правил завершена: выполнено ${execCount}, пропущено ${skipCount}`,
          skipCount > 0 ? "warning" : "success"
        );
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("rules-list").addEventListener("change", async (e) => {
    const toggle = e.target.closest("[data-toggle-rule]");
    if (!toggle) return;
    try {
      const res = await api.updateRule(Number(toggle.dataset.toggleRule), {
        enabled: toggle.checked,
      });
      applySnapshot(res.snapshot);
      showToast(
        `Правило «${res.rule.name}» ${res.rule.enabled ? "включено" : "отключено"}`,
        "info"
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("rules-list").addEventListener("click", async (e) => {
    const delBtn = e.target.closest("[data-delete-rule]");
    if (!delBtn) return;
    try {
      const res = await api.deleteRule(Number(delBtn.dataset.deleteRule));
      applySnapshot(res.snapshot);
      showToast("Правило автоматизации удалено", "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Adaptation reset
  $("btn-reset-adaptation").addEventListener("click", () => {
    openConfirm(
      "Сбросить параметры адаптации",
      "Все коэффициенты спроса вернутся к базовому значению ×1.00, а история пересчётов очистится. Проведённые операции, остатки и деньги не изменятся.",
      async () => {
        const res = await api.resetAdaptation();
        applySnapshot(res.snapshot);
        showToast("Параметры адаптации сброшены к ×1.00 (история операций сохранена)", "info");
      }
    );
  });

  // Full game reset
  $("btn-open-reset-game").addEventListener("click", () => {
    openConfirm(
      "Начать игру заново",
      "Прогресс, все операции, остатки, филиалы и параметры адаптации будут сброшены к первому дню в уличном ларьке.",
      async () => {
        stopLiveMode();
        const res = await api.resetGame();
        appState.selectedStoreId = null;
        appState.opsFilters.page = 1;
        applySnapshot(res.snapshot);
        showToast("Игра сброшена к начальному состоянию ларька", "info");
      }
    );
  });

  // Native <dialog> handlers
  const dialog = $("confirm-dialog");
  $("confirm-cancel").addEventListener("click", () => {
    pendingConfirmAction = null;
    dialog.close();
  });
  $("confirm-ok").addEventListener("click", async () => {
    const fn = pendingConfirmAction;
    pendingConfirmAction = null;
    dialog.close();
    if (fn) {
      try {
        await fn();
      } catch (err) {
        showToast(err.message, "error");
      }
    }
  });
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) {
      pendingConfirmAction = null;
      dialog.close();
    }
  });
}

function init() {
  hydrateIcons();
  worldCanvas = new StoreWorldCanvas($("store-canvas"), {
    onSelectProduct: (storeId, productId) => {
      $("qt-store").value = String(storeId);
      if (appState.snapshot) renderQuickTradeBar(appState.snapshot);
      $("qt-product").value = String(productId);
      updateQuickTradeCalc();
    },
    onSelectStore: (storeId) => {
      appState.selectedStoreId = storeId;
      loadState();
    },
  });
  bindEvents();
  loadState();

  window.addEventListener("resize", () => {
    if (appState.snapshot && appState.activeTab === "overview") {
      renderDailyChart($("daily-chart"), appState.snapshot.daily_series, appState.chartMode);
    }
    if (appState.snapshot && appState.activeTab === "adaptation") {
      renderAdaptationCurvePanel(appState.snapshot);
    }
  });
}

init();
