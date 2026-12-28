/**
 * Architectural 2D Canvas world for Prilavok.
 * Renders Stage 1 (Street Stall), Stage 2 (Neighborhood Shop), and Stage 3 (3-Branch Retail Chain)
 * directly from live SQLite inventory, with animated shoppers, delivery vans, receipt cues,
 * and interactive shelf click selection.
 */

import { formatMoney } from "./format.js";

const CATEGORY_COLORS = {
  "Напитки": "#2C6E58",
  "Выпечка": "#C6833A",
  "Гастрономия": "#B84C42",
  "Бакалея": "#5B6F8A",
};

const SHORT_NAMES = {
  "COF-01": "Кофе",
  "BUN-02": "Булочка",
  "WAT-03": "Вода",
  "SND-04": "Сэндвич",
  "BER-05": "Клубника",
  "CHS-06": "Сыр",
  "BRD-07": "Хлеб",
  "OIL-08": "Масло",
  "TEA-09": "Чай",
  "GRN-10": "Гранола",
};

const SHOPPER_COATS = ["#3E5266", "#8C5A3C", "#4C6A5B", "#6D5668", "#4B4842"];

export class StoreWorldCanvas {
  constructor(canvas, { onSelectProduct, onSelectStore } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelectProduct = onSelectProduct || (() => {});
    this.onSelectStore = onSelectStore || (() => {});

    this.snapshot = null;
    this.selectedStoreId = null; // null means All Chain on Stage 3, or primary store on Stage 1-2
    this.selectedProductId = null;

    this.hitBoxes = []; // { x, y, w, h, kind: 'product'|'store', id, item }
    this.hoveredHit = null;

    this.shoppers = [];
    this.floaters = [];
    this.van = null;
    this.rainDrops = Array.from({ length: 34 }, () => ({
      x: Math.random() * 880,
      y: Math.random() * 320,
      len: 10 + Math.random() * 8,
    }));
    this.cloudOffset = 0;
    this.lastTime = 0;
    this.reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    this._seedShoppers(4);
    this._bindEvents();
    this._resize();
    this._raf = requestAnimationFrame((ts) => this._loop(ts));
  }

  _bindEvents() {
    window.addEventListener("resize", () => this._resize());

    this.canvas.addEventListener("mousemove", (e) => {
      const pt = this._pointerCoords(e);
      const hit = this.hitBoxes.find(
        (b) => pt.x >= b.x && pt.x <= b.x + b.w && pt.y >= b.y && pt.y <= b.y + b.h
      );
      this.hoveredHit = hit || null;
      this.canvas.style.cursor = hit ? "pointer" : "default";
    });

    this.canvas.addEventListener("mouseleave", () => {
      this.hoveredHit = null;
    });

    this.canvas.addEventListener("click", (e) => {
      const pt = this._pointerCoords(e);
      const hit = this.hitBoxes.find(
        (b) => pt.x >= b.x && pt.x <= b.x + b.w && pt.y >= b.y && pt.y <= b.y + b.h
      );
      if (!hit) return;
      if (hit.kind === "product") {
        this.selectedProductId = hit.id;
        this.onSelectProduct(hit.item.store_id, hit.item.product_id);
      } else if (hit.kind === "store") {
        this.onSelectStore(hit.id);
      }
    });
  }

  _pointerCoords(event) {
    const rect = this.canvas.getBoundingClientRect();
    return {
      x: event.clientX - rect.left,
      y: event.clientY - rect.top,
    };
  }

  _resize() {
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.width = rect.width;
    this.height = rect.height;
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  setState(snapshot, selectedStoreId, selectedProductId) {
    this.snapshot = snapshot;
    this.selectedStoreId = selectedStoreId;
    if (selectedProductId) this.selectedProductId = selectedProductId;

    const stage = snapshot?.state?.stage || 1;
    const desiredCount = stage === 1 ? 4 : stage === 2 ? 7 : 10;
    if (this.shoppers.length < desiredCount) {
      this._seedShoppers(desiredCount - this.shoppers.length);
    } else if (this.shoppers.length > desiredCount) {
      this.shoppers.length = desiredCount;
    }
    this._resize();
  }

  _seedShoppers(count) {
    for (let i = 0; i < count; i++) {
      const dir = Math.random() > 0.5 ? 1 : -1;
      this.shoppers.push({
        x: Math.random() * 820,
        y: 268 + Math.random() * 26,
        dir,
        speed: 18 + Math.random() * 18,
        coat: SHOPPER_COATS[Math.floor(Math.random() * SHOPPER_COATS.length)],
        pauseTimer: 0,
        hasBag: Math.random() > 0.5,
      });
    }
  }

  triggerSale(productId, amount) {
    const box = this.hitBoxes.find((b) => b.kind === "product" && b.id === productId);
    const x = box ? box.x + box.w / 2 : (this.width || 600) * 0.65;
    const y = box ? box.y : 160;
    this._addFloater(x, y, `+${formatMoney(amount)}`, "#197344");
    this._spawnVisitShopper(x, true);
  }

  triggerSupply(productId, qty, isAuto = false) {
    const box = this.hitBoxes.find((b) => b.kind === "product" && b.id === productId);
    const x = box ? box.x + box.w / 2 : (this.width || 600) * 0.45;
    const y = box ? box.y : 150;
    const label = isAuto ? `Автозаказ +${qty} шт.` : `Поставка +${qty} шт.`;
    this._addFloater(x, y, label, "#1F6B4D");
    this._triggerVan(label);
  }

  triggerStockout(productId) {
    const box = this.hitBoxes.find((b) => b.kind === "product" && b.id === productId);
    const x = box ? box.x + box.w / 2 : (this.width || 600) * 0.5;
    const y = box ? box.y : 165;
    this._addFloater(x, y, "Полка пуста", "#B9382C");
  }

  triggerSimulationBurst(report) {
    const w = this.width || 700;
    this.floaters = [];
    if (report.revenue > 0) {
      this._addFloater(w * 0.28, 30, `+${formatMoney(report.revenue)} (${report.units_sold} шт.)`, "#197344");
    }
    if (report.automation_executed > 0) {
      this._triggerVan(`Автозаказов: ${report.automation_executed}`);
    }
    if (report.stockouts > 0) {
      this._addFloater(w * 0.72, 30, `Упущенный спрос: ${report.stockouts} шт.`, "#9A5B13");
    }
    for (let i = 0; i < 3; i++) {
      this._spawnVisitShopper(w * (0.28 + i * 0.2), true);
    }
  }

  _spawnVisitShopper(targetX, withBag) {
    if (this.shoppers.length > 14) return;
    this.shoppers.push({
      x: targetX + (Math.random() > 0.5 ? -80 : 80),
      y: 266 + Math.random() * 18,
      dir: Math.random() > 0.5 ? 1 : -1,
      speed: 28,
      coat: SHOPPER_COATS[Math.floor(Math.random() * SHOPPER_COATS.length)],
      pauseTimer: 0.9,
      hasBag: withBag,
    });
  }

  _triggerVan(label) {
    this.van = {
      x: -130,
      targetX: 28,
      phase: "entering", // entering -> parked -> leaving
      timer: 2.1,
      label,
    };
  }

  _addFloater(x, y, text, color) {
    this.floaters.push({ x, y, text, color, life: 1.8, maxLife: 1.8 });
  }

  _loop(ts) {
    const dt = Math.min(0.05, (ts - (this.lastTime || ts)) / 1000);
    this.lastTime = ts;

    if (!this.reducedMotion) {
      this._update(dt);
    }
    this._render();
    this._raf = requestAnimationFrame((nextTs) => this._loop(nextTs));
  }

  _update(dt) {
    const w = this.width || 800;

    for (const s of this.shoppers) {
      if (s.pauseTimer > 0) {
        s.pauseTimer -= dt;
        continue;
      }
      s.x += s.dir * s.speed * dt;
      if (s.x < -24) {
        s.x = -24;
        s.dir = 1;
      } else if (s.x > w + 24) {
        s.x = w + 24;
        s.dir = -1;
      }
      // Occasional brief pause in front of the storefront
      if (Math.random() < 0.004 && s.x > w * 0.18 && s.x < w * 0.82) {
        s.pauseTimer = 0.8 + Math.random() * 1.1;
      }
    }

    if (this.van) {
      if (this.van.phase === "entering") {
        this.van.x += (this.van.targetX - this.van.x) * Math.min(1, dt * 5.2);
        if (Math.abs(this.van.x - this.van.targetX) < 1.5) {
          this.van.phase = "parked";
        }
      } else if (this.van.phase === "parked") {
        this.van.timer -= dt;
        if (this.van.timer <= 0) {
          this.van.phase = "leaving";
        }
      } else {
        this.van.x += 170 * dt;
        if (this.van.x > w + 150) {
          this.van = null;
        }
      }
    }

    for (let i = this.floaters.length - 1; i >= 0; i--) {
      const f = this.floaters[i];
      f.life -= dt;
      f.y -= 18 * dt;
      if (f.life <= 0) this.floaters.splice(i, 1);
    }

    this.cloudOffset = (this.cloudOffset + dt * 7) % (w + 220);
    if (this.snapshot?.weather?.code === "rain") {
      const h = this.height || 336;
      for (const drop of this.rainDrops) {
        drop.y += 260 * dt;
        drop.x -= 48 * dt;
        if (drop.y > h - 42) {
          drop.y = -12;
          drop.x = Math.random() * (w + 90);
        }
      }
    }
  }

  _render() {
    const ctx = this.ctx;
    const w = this.width;
    const h = this.height;
    if (!w || !h) return;

    this.hitBoxes = [];
    ctx.clearRect(0, 0, w, h);

    // 1. Daylight paper sky & weather-tuned atmospheric horizon
    const weatherCode = this.snapshot?.weather?.code || "sunny";
    const skyColors = {
      sunny: "#F3EFE6",
      cloudy: "#EEECE6",
      rain: "#E7EAEB",
      market_day: "#F5F0E4",
    };
    ctx.fillStyle = skyColors[weatherCode] || "#F2EFE7";
    ctx.fillRect(0, 0, w, h);

    // Subtle weather sky motifs (sun disk, paper clouds, or festival bunting)
    if (weatherCode === "sunny") {
      ctx.fillStyle = "rgba(218, 174, 92, 0.24)";
      ctx.beginPath();
      ctx.arc(w - 58, 44, 24, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "rgba(218, 174, 92, 0.45)";
      ctx.beginPath();
      ctx.arc(w - 58, 44, 14, 0, Math.PI * 2);
      ctx.fill();
    } else if (weatherCode === "cloudy" || weatherCode === "rain") {
      ctx.fillStyle = weatherCode === "rain" ? "rgba(148, 158, 165, 0.28)" : "rgba(255, 255, 255, 0.65)";
      const c1 = ((this.cloudOffset + 40) % (w + 180)) - 90;
      const c2 = ((this.cloudOffset * 0.7 + w * 0.52) % (w + 180)) - 90;
      this._roundRect(ctx, c1, 22, 86, 20, 10);
      ctx.fill();
      this._roundRect(ctx, c2, 36, 108, 22, 11);
      ctx.fill();
    } else if (weatherCode === "market_day") {
      // Quiet celebratory street bunting strung across upper horizon
      ctx.strokeStyle = "rgba(28, 25, 21, 0.16)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, 18);
      ctx.quadraticCurveTo(w / 2, 42, w, 18);
      ctx.stroke();
      const flags = 12;
      for (let i = 1; i < flags; i++) {
        const t = i / flags;
        const fx = t * w;
        const fy = (1 - t) * (1 - t) * 18 + 2 * (1 - t) * t * 42 + t * t * 18;
        ctx.fillStyle = i % 2 === 0 ? "#1F6B4D" : "#C6833A";
        ctx.beginPath();
        ctx.moveTo(fx - 7, fy);
        ctx.lineTo(fx + 7, fy);
        ctx.lineTo(fx, fy + 11);
        ctx.closePath();
        ctx.fill();
      }
    }

    // Subtle distant neighborhood skyline silhouette
    ctx.fillStyle = weatherCode === "rain" ? "#DCE0E1" : "#E8E3D8";
    const bgBlocks = [
      [0.02, 84, 0.14],
      [0.14, 108, 0.16],
      [0.32, 76, 0.18],
      [0.54, 114, 0.15],
      [0.72, 92, 0.16],
      [0.86, 100, 0.14],
    ];
    for (const [rx, bh, rw] of bgBlocks) {
      ctx.fillRect(rx * w, h - 84 - bh, rw * w, bh);
    }

    // Sidewalk & curb
    const walkY = h - 78;
    ctx.fillStyle = "#E3DDD1";
    ctx.fillRect(0, walkY, w, 46);
    ctx.fillStyle = "#D4CDC0";
    ctx.fillRect(0, walkY + 46, w, 4);
    // Street surface
    ctx.fillStyle = "#DCD6CA";
    ctx.fillRect(0, walkY + 50, w, h - (walkY + 50));

    // Sidewalk stone seams
    ctx.strokeStyle = "rgba(28, 25, 21, 0.06)";
    ctx.lineWidth = 1;
    for (let x = 24; x < w; x += 64) {
      ctx.beginPath();
      ctx.moveTo(x, walkY);
      ctx.lineTo(x - 10, walkY + 46);
      ctx.stroke();
    }

    if (!this.snapshot) return;
    const stage = this.snapshot.state.stage;
    const isChainOverview = stage === 3 && this.selectedStoreId === null;

    if (isChainOverview) {
      this._drawChainOverview(ctx, w, walkY);
    } else if (stage === 1) {
      this._drawStreetStall(ctx, w, walkY);
    } else {
      this._drawShopInterior(ctx, w, walkY, stage);
    }

    // Draw shoppers strolling along sidewalk
    const isRain = weatherCode === "rain";
    for (const s of this.shoppers) {
      this._drawShopper(ctx, s, walkY, isRain);
    }

    // Draw supplier delivery van if active
    if (this.van) {
      this._drawVan(ctx, this.van, walkY + 48);
    }

    // Rain streaks overlay when weather is rainy
    if (isRain) {
      ctx.strokeStyle = "rgba(74, 96, 112, 0.25)";
      ctx.lineWidth = 1;
      for (const d of this.rainDrops) {
        ctx.beginPath();
        ctx.moveTo(d.x, d.y);
        ctx.lineTo(d.x - 3, d.y + d.len);
        ctx.stroke();
      }
    }

    // Draw floating operation cues
    for (const f of this.floaters) {
      const alpha = Math.min(1, f.life / 0.45);
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.font = '500 12px "JetBrains Mono", monospace';
      const tw = ctx.measureText(f.text).width;
      const px = Math.max(12, Math.min(w - tw - 24, f.x - tw / 2 - 8));
      const py = Math.max(18, f.y - 14);
      this._roundRect(ctx, px, py, tw + 16, 22, 6);
      ctx.fillStyle = "#FDFCF9";
      ctx.fill();
      ctx.strokeStyle = f.color;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = f.color;
      ctx.fillText(f.text, px + 8, py + 15);
      ctx.restore();
    }

    // Hover tooltip on shelf/branch
    if (this.hoveredHit) {
      this._drawHoverTooltip(ctx, w, this.hoveredHit);
    }
  }

  _drawStreetStall(ctx, w, walkY) {
    const bw = Math.min(540, w - 64);
    const bh = 188;
    const bx = Math.round((w - bw) / 2);
    const by = walkY - bh + 4;

    // Ground shadow
    ctx.fillStyle = "rgba(28, 25, 21, 0.08)";
    this._roundRect(ctx, bx - 6, walkY - 4, bw + 12, 10, 5);
    ctx.fill();

    // Kiosk main timber body
    ctx.fillStyle = "#FDFCF9";
    ctx.strokeStyle = "rgba(28, 25, 21, 0.18)";
    ctx.lineWidth = 1.5;
    this._roundRect(ctx, bx, by + 26, bw, bh - 26, 8);
    ctx.fill();
    ctx.stroke();

    // Lower wooden counter paneling
    const counterY = by + 132;
    ctx.fillStyle = "#DFCBB1";
    ctx.fillRect(bx + 1, counterY, bw - 2, bh - 133);
    ctx.strokeStyle = "rgba(28, 25, 21, 0.1)";
    for (let px = bx + 28; px < bx + bw - 10; px += 28) {
      ctx.beginPath();
      ctx.moveTo(px, counterY);
      ctx.lineTo(px, by + bh);
      ctx.stroke();
    }
    // Countertop oak plank
    ctx.fillStyle = "#B98D5A";
    this._roundRect(ctx, bx - 8, counterY - 7, bw + 16, 10, 4);
    ctx.fill();

    // Interior backwall inside service window
    ctx.fillStyle = "#F6F2E8";
    ctx.fillRect(bx + 14, by + 44, bw - 28, 80);

    // Striped grocer awning (forest green & warm paper)
    this._drawAwning(ctx, bx - 10, by + 4, bw + 20, 32, 11);

    // Signboard above awning
    const signW = Math.min(220, bw * 0.56);
    const signX = bx + (bw - signW) / 2;
    ctx.fillStyle = "#1C1915";
    this._roundRect(ctx, signX, by - 16, signW, 24, 5);
    ctx.fill();
    ctx.fillStyle = "#FDFCF9";
    ctx.font = '500 12px "Golos Text", sans-serif';
    ctx.textAlign = "center";
    const storeName = this.snapshot.active_stores[0]?.name || "Киоск у метро";
    ctx.fillText(storeName, signX + signW / 2, by);
    ctx.textAlign = "left";

    // Draw interactive shelf slots for Stage 1 products
    const items = this._getScopedInventory();
    const shelfAreaX = bx + 24;
    const shelfAreaW = bw - 110;
    this._drawShelfRow(ctx, items.slice(0, 4), shelfAreaX, by + 54, shelfAreaW, 64);

    // Small vintage cash register on right counter side
    const regX = bx + bw - 74;
    const regY = counterY - 34;
    ctx.fillStyle = "#3E4B44";
    this._roundRect(ctx, regX, regY, 46, 27, 4);
    ctx.fill();
    ctx.fillStyle = "#1F6B4D";
    ctx.fillRect(regX + 6, regY + 5, 22, 8);
    ctx.fillStyle = "#EFECE5";
    ctx.fillRect(regX + 32, regY + 5, 8, 12);
  }

  _drawShopInterior(ctx, w, walkY, stage) {
    const bw = Math.min(720, w - 40);
    const bh = 212;
    const bx = Math.round((w - bw) / 2);
    const by = walkY - bh + 4;

    // Ground shadow
    ctx.fillStyle = "rgba(28, 25, 21, 0.08)";
    this._roundRect(ctx, bx - 6, walkY - 4, bw + 12, 10, 5);
    ctx.fill();

    // Storefront architectural shell
    ctx.fillStyle = "#FDFCF9";
    ctx.strokeStyle = "rgba(28, 25, 21, 0.18)";
    ctx.lineWidth = 1.5;
    this._roundRect(ctx, bx, by + 24, bw, bh - 24, 10);
    ctx.fill();
    ctx.stroke();

    // Warm interior room
    ctx.fillStyle = "#F7F3EA";
    ctx.fillRect(bx + 12, by + 44, bw - 24, bh - 54);

    // Awning
    this._drawAwning(ctx, bx - 8, by + 6, bw + 16, 28, 15);

    // Architectural fascia sign
    const activeStore =
      this.snapshot.active_stores.find((s) => s.id === this.selectedStoreId) ||
      this.snapshot.active_stores[0];
    const signW = Math.min(280, bw * 0.55);
    const signX = bx + (bw - signW) / 2;
    ctx.fillStyle = "#1C1915";
    this._roundRect(ctx, signX, by - 16, signW, 24, 5);
    ctx.fill();
    ctx.fillStyle = "#FDFCF9";
    ctx.font = '500 12px "Golos Text", sans-serif';
    ctx.textAlign = "center";
    const label = stage === 3 ? `${activeStore?.name || "Филиал"} · Сеть` : activeStore?.name || "Магазин";
    ctx.fillText(label, signX + signW / 2, by);
    ctx.textAlign = "left";

    // Glass entrance door on far right
    const doorW = 64;
    const doorX = bx + bw - doorW - 18;
    const doorY = by + 72;
    ctx.fillStyle = "#E8F0EC";
    ctx.strokeStyle = "#1F6B4D";
    ctx.lineWidth = 1.5;
    this._roundRect(ctx, doorX, doorY, doorW, bh - 76, 4);
    ctx.fill();
    ctx.stroke();
    // Door handle & push bar
    ctx.fillStyle = "#1F6B4D";
    ctx.fillRect(doorX + 10, doorY + 56, 4, 18);

    // Two rows of shelves with consistent 5-column rhythm
    const items = this._getScopedInventory();
    const shelvesW = bw - doorW - 56;
    const topRow = items.slice(0, 5);
    const bottomRow = items.slice(5, 10);

    this._drawShelfRow(ctx, topRow, bx + 22, by + 54, shelvesW, 62, 5);
    if (bottomRow.length > 0) {
      this._drawShelfRow(ctx, bottomRow, bx + 22, by + 128, shelvesW, 62, 5);
    }
  }

  _drawChainOverview(ctx, w, walkY) {
    const stores = this.snapshot.active_stores;
    const gap = 16;
    const padX = 24;
    const cardW = Math.floor((w - padX * 2 - gap * (stores.length - 1)) / Math.max(1, stores.length));
    const cardH = 176;
    const by = walkY - cardH + 4;

    stores.forEach((st, idx) => {
      const bx = padX + idx * (cardW + gap);
      const isHovered = this.hoveredHit?.kind === "store" && this.hoveredHit.id === st.id;

      // Shadow
      ctx.fillStyle = "rgba(28, 25, 21, 0.07)";
      this._roundRect(ctx, bx - 2, walkY - 3, cardW + 4, 8, 4);
      ctx.fill();

      // Store facade
      ctx.fillStyle = isHovered ? "#F9F7F1" : "#FDFCF9";
      ctx.strokeStyle = isHovered ? "#1F6B4D" : "rgba(28, 25, 21, 0.16)";
      ctx.lineWidth = isHovered ? 2 : 1.5;
      this._roundRect(ctx, bx, by + 22, cardW, cardH - 22, 10);
      ctx.fill();
      ctx.stroke();

      // Mini awning
      this._drawAwning(ctx, bx - 4, by + 4, cardW + 8, 24, 7);

      // Branch title
      ctx.fillStyle = "#1C1915";
      ctx.font = '500 13px "Golos Text", sans-serif';
      ctx.fillText(st.name, bx + 14, by + 50, cardW - 28);

      // Fill meter for warehouse capacity
      const pct = Math.min(1, st.used_capacity / Math.max(1, st.capacity));
      ctx.fillStyle = "#70685D";
      ctx.font = '400 11px "JetBrains Mono", monospace';
      ctx.fillText(`Остаток: ${st.used_capacity} / ${st.capacity} ед.`, bx + 14, by + 72);

      ctx.fillStyle = "#ECE8DF";
      this._roundRect(ctx, bx + 14, by + 80, cardW - 28, 8, 4);
      ctx.fill();
      ctx.fillStyle = pct < 0.15 ? "#B9382C" : "#1F6B4D";
      if (pct > 0) {
        this._roundRect(ctx, bx + 14, by + 80, Math.max(8, (cardW - 28) * pct), 8, 4);
        ctx.fill();
      }

      // Mini shelf visualization inside branch window
      const branchInv = this.snapshot.inventory.filter((i) => i.store_id === st.id);
      const maxMini = cardW < 150 ? 3 : 5;
      const cols = Math.min(maxMini, branchInv.length);
      const miniGap = cardW < 150 ? 4 : 6;
      const miniW = Math.max(8, (cardW - 28 - miniGap * (cols - 1)) / Math.max(1, cols));
      branchInv.slice(0, maxMini).forEach((item, j) => {
        const mx = bx + 14 + j * (miniW + miniGap);
        const my = by + 104;
        ctx.fillStyle = "#F1EEE7";
        this._roundRect(ctx, mx, my, miniW, 38, 4);
        ctx.fill();
        const fillH = Math.min(28, Math.round((Math.min(item.quantity, 25) / 25) * 28));
        if (fillH > 0 && miniW > 6) {
          ctx.fillStyle = CATEGORY_COLORS[item.category] || "#1F6B4D";
          this._roundRect(ctx, mx + 3, my + 34 - fillH, miniW - 6, fillH, 2);
          ctx.fill();
        }
      });

      // Retail stock value footer
      ctx.fillStyle = "#575047";
      ctx.font = '400 11px "Golos Text", sans-serif';
      ctx.fillText(`Аренда: ${formatMoney(st.rent_per_day)}/день`, bx + 14, by + 154);
      ctx.fillStyle = "#1F6B4D";
      ctx.font = '500 11px "Golos Text", sans-serif';
      ctx.fillText("Открыть точку →", bx + 14, by + 168);

      this.hitBoxes.push({
        x: bx,
        y: by + 4,
        w: cardW,
        h: cardH,
        kind: "store",
        id: st.id,
        item: st,
      });
    });
  }

  _drawAwning(ctx, x, y, w, h, stripes) {
    const sw = w / stripes;
    for (let i = 0; i < stripes; i++) {
      ctx.fillStyle = i % 2 === 0 ? "#1F6B4D" : "#FAF8F3";
      ctx.fillRect(x + i * sw, y, sw + 0.5, h - 6);
      // Scalloped bottom valance
      ctx.beginPath();
      ctx.arc(x + i * sw + sw / 2, y + h - 6, sw / 2, 0, Math.PI);
      ctx.fill();
    }
    ctx.strokeStyle = "rgba(28, 25, 21, 0.14)";
    ctx.lineWidth = 1;
    ctx.strokeRect(x, y, w, h - 6);
  }

  _drawShelfRow(ctx, items, x, y, totalW, rowH, fixedCols = null) {
    if (!items.length) return;
    const gap = 10;
    const colsCount = fixedCols || items.length;
    const slotW = (totalW - gap * (colsCount - 1)) / colsCount;

    // Wooden shelf plank
    ctx.fillStyle = "#CBB597";
    this._roundRect(ctx, x - 4, y + rowH - 6, totalW + 8, 6, 2);
    ctx.fill();

    items.forEach((item, idx) => {
      const sx = x + idx * (slotW + gap);
      const sy = y;
      const isSelected = this.selectedProductId === item.product_id;
      const isHovered = this.hoveredHit?.kind === "product" && this.hoveredHit.id === item.product_id;

      ctx.fillStyle = isSelected ? "rgba(31, 107, 77, 0.08)" : "#EFECE5";
      ctx.strokeStyle = isSelected
        ? "#1F6B4D"
        : isHovered
          ? "rgba(28, 25, 21, 0.35)"
          : "rgba(28, 25, 21, 0.1)";
      ctx.lineWidth = isSelected ? 1.5 : 1;
      this._roundRect(ctx, sx, sy, slotW, rowH - 8, 6);
      ctx.fill();
      ctx.stroke();

      // Visual stacked product units (up to 12 mini boxes proportional to stock)
      const visualUnits = Math.min(12, Math.ceil(item.quantity / 2));
      const color = CATEGORY_COLORS[item.category] || "#1F6B4D";
      if (item.quantity === 0) {
        ctx.strokeStyle = "rgba(185, 56, 44, 0.45)";
        ctx.setLineDash([3, 3]);
        this._roundRect(ctx, sx + 8, sy + 16, slotW - 16, 22, 3);
        ctx.stroke();
        ctx.setLineDash([]);
      } else {
        const cols = 4;
        const uw = Math.max(6, (slotW - 18) / cols - 2);
        const uh = 7;
        for (let u = 0; u < visualUnits; u++) {
          const col = u % cols;
          const row = Math.floor(u / cols);
          const ux = sx + 8 + col * (uw + 2);
          const uy = sy + rowH - 22 - row * (uh + 2);
          ctx.fillStyle = color;
          this._roundRect(ctx, ux, uy, uw, uh, 2);
          ctx.fill();
        }
      }

      // Product short label & live quantity
      ctx.fillStyle = "#1C1915";
      ctx.font = '500 11px "Golos Text", sans-serif';
      const shortName = SHORT_NAMES[item.sku] || item.product_name.split(" ")[0];
      ctx.fillText(shortName, sx + 6, sy + 13, slotW - 30);

      ctx.fillStyle = item.quantity === 0 ? "#B9382C" : item.quantity <= 6 ? "#9A5B13" : "#575047";
      ctx.font = '500 11px "JetBrains Mono", monospace';
      ctx.textAlign = "right";
      ctx.fillText(`${item.quantity}`, sx + slotW - 6, sy + 13);
      ctx.textAlign = "left";

      this.hitBoxes.push({
        x: sx,
        y: sy,
        w: slotW,
        h: rowH - 6,
        kind: "product",
        id: item.product_id,
        item,
      });
    });
  }

  _drawShopper(ctx, s, walkY, isRain = false) {
    const x = s.x;
    const y = walkY + 28 + (s.y - 268) * 0.45;
    // Shadow
    ctx.fillStyle = "rgba(28, 25, 21, 0.14)";
    ctx.beginPath();
    ctx.ellipse(x, y + 2, 7, 2.5, 0, 0, Math.PI * 2);
    ctx.fill();

    // Coat / torso
    ctx.fillStyle = s.coat;
    this._roundRect(ctx, x - 5, y - 16, 10, 14, 3);
    ctx.fill();

    // Head
    ctx.fillStyle = "#D8B392";
    ctx.beginPath();
    ctx.arc(x, y - 20, 4, 0, Math.PI * 2);
    ctx.fill();

    // Umbrella on rainy days
    if (isRain) {
      ctx.fillStyle = "#1F6B4D";
      ctx.beginPath();
      ctx.arc(x, y - 24, 9, Math.PI, 0);
      ctx.fill();
    }

    // Shopping bag
    if (s.hasBag) {
      ctx.fillStyle = "#1F6B4D";
      ctx.fillRect(x + (s.dir > 0 ? 4 : -9), y - 9, 5, 7);
    }
  }

  _drawVan(ctx, van, roadY) {
    const x = van.x;
    const y = roadY - 28;
    // Cargo box
    ctx.fillStyle = "#FDFCF9";
    ctx.strokeStyle = "#1C1915";
    ctx.lineWidth = 1.4;
    this._roundRect(ctx, x, y, 66, 30, 4);
    ctx.fill();
    ctx.stroke();

    // Green brand stripe on van
    ctx.fillStyle = "#1F6B4D";
    ctx.fillRect(x + 1, y + 18, 64, 5);

    // Cab
    ctx.fillStyle = "#EFECE5";
    this._roundRect(ctx, x + 66, y + 8, 24, 22, 4);
    ctx.fill();
    ctx.stroke();
    // Windshield
    ctx.fillStyle = "#BFD1C9";
    ctx.fillRect(x + 74, y + 11, 13, 9);

    // Wheels
    ctx.fillStyle = "#1C1915";
    ctx.beginPath();
    ctx.arc(x + 18, y + 31, 5.5, 0, Math.PI * 2);
    ctx.arc(x + 74, y + 31, 5.5, 0, Math.PI * 2);
    ctx.fill();

    // Delivery label above van
    if (van.label) {
      ctx.font = '500 11px "Golos Text", sans-serif';
      const tw = ctx.measureText(van.label).width;
      ctx.fillStyle = "#1C1915";
      this._roundRect(ctx, x + 4, y - 22, tw + 14, 18, 5);
      ctx.fill();
      ctx.fillStyle = "#FDFCF9";
      ctx.fillText(van.label, x + 11, y - 9);
    }
  }

  _drawHoverTooltip(ctx, w, hit) {
    let text = "";
    if (hit.kind === "product") {
      const it = hit.item;
      text = `${it.product_name} · ${it.quantity} шт. · ${formatMoney(it.sale_price)} · спрос ×${Number(it.demand_multiplier).toFixed(2)}`;
    } else if (hit.kind === "store") {
      text = `${hit.item.name} · нажмите, чтобы перейти к управлению точкой`;
    }
    if (!text) return;

    ctx.font = '500 12px "Golos Text", sans-serif';
    const tw = ctx.measureText(text).width;
    const boxW = tw + 18;
    const tx = Math.max(12, Math.min(w - boxW - 12, hit.x + hit.w / 2 - boxW / 2));
    const ty = Math.max(8, hit.y - 30);

    ctx.fillStyle = "#1C1915";
    this._roundRect(ctx, tx, ty, boxW, 24, 6);
    ctx.fill();
    ctx.fillStyle = "#FDFCF9";
    ctx.fillText(text, tx + 9, ty + 16);
  }

  _getScopedInventory() {
    if (!this.snapshot) return [];
    const targetStoreId = this.selectedStoreId || this.snapshot.active_stores[0]?.id;
    return this.snapshot.inventory.filter((i) => i.store_id === targetStoreId);
  }

  _roundRect(ctx, x, y, w, h, r) {
    if (w <= 0 || h <= 0) return;
    const radius = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }
}
