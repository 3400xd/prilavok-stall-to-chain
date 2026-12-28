/** Consistent tabular formatting helpers for currency, counts, and operation types. */

const NUM_FMT = new Intl.NumberFormat("ru-RU");

export function formatMoney(value) {
  const num = Math.round(Number(value) || 0);
  return `${NUM_FMT.format(num)} ₽`;
}

export function formatSignedMoney(value) {
  const num = Math.round(Number(value) || 0);
  if (num > 0) return `+${NUM_FMT.format(num)} ₽`;
  if (num < 0) return `−${NUM_FMT.format(Math.abs(num))} ₽`;
  return "0 ₽";
}

export function formatNumber(value) {
  return NUM_FMT.format(Math.round(Number(value) || 0));
}

export function formatMultiplier(value) {
  return `×${Number(value || 1).toFixed(2)}`;
}

export const OP_TYPE_META = {
  sale: { label: "Продажа", cls: "type-sale" },
  supply: { label: "Поставка", cls: "type-supply" },
  rent: { label: "Аренда", cls: "type-rent" },
  expansion: { label: "Расширение", cls: "type-expansion" },
  owner_draw: { label: "Вывод себе", cls: "type-owner" },
  owner_invest: { label: "Взнос в кассу", cls: "type-owner" },
  transfer_out: { label: "Перемещение −", cls: "type-transfer" },
  transfer_in: { label: "Перемещение +", cls: "type-transfer" },
  stockout: { label: "Нет товара", cls: "type-stockout" },
};

export const SOURCE_LABELS = {
  manual: "Вручную",
  simulation: "Симуляция",
  automation: "Автоправило",
  system: "Старт",
};

export function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
