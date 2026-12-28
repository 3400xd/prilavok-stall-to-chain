/** Consistent 16px Lucide-style linear SVG icons (stroke-width 1.5, currentColor). */

const ICON_PATHS = {
  store:
    '<path d="M2 7l1.5-4h9L14 7"/><path d="M2 7a2 2 0 0 0 4 0 2 2 0 0 0 4 0 2 2 0 0 0 4 0"/><path d="M3.5 9v5h9V9"/><path d="M6.5 14v-3h3v3"/>',
  boxes:
    '<path d="M2 10.5L8 14l6-3.5"/><path d="M2 6.5L8 10l6-3.5L8 3 2 6.5z"/><path d="M2 6.5v4"/><path d="M14 6.5v4"/><path d="M8 10v4"/>',
  receipt:
    '<path d="M3 2v12l2-1.2L7 14l2-1.2L11 14l2-1.2V2H3z"/><path d="M5.5 6h5"/><path d="M5.5 9h3.5"/>',
  sliders:
    '<path d="M2 4h12"/><path d="M2 8h12"/><path d="M2 12h12"/><circle cx="5.5" cy="4" r="1.5" fill="currentColor"/><circle cx="10.5" cy="8" r="1.5" fill="currentColor"/><circle cx="6.5" cy="12" r="1.5" fill="currentColor"/>',
  activity:
    '<path d="M1.5 8.5h3l2-5 3 9 2-4h3"/>',
  play:
    '<path d="M4.5 3.2L12.5 8l-8 4.8V3.2z"/>',
  truck:
    '<path d="M1.5 4h8.5v7.5H1.5z"/><path d="M10 6.5h2.8l1.7 2.2v2.8H10"/><circle cx="4.2" cy="12.5" r="1.3"/><circle cx="12" cy="12.5" r="1.3"/>',
  "shopping-bag":
    '<path d="M3.5 5.5h9l-.7 8H4.2l-.7-8z"/><path d="M5.8 5.5V4.2a2.2 2.2 0 0 1 4.4 0v1.3"/>',
  search:
    '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L14 14"/>',
  menu:
    '<path d="M2.5 4.5h11"/><path d="M2.5 8h11"/><path d="M2.5 11.5h11"/>',
  close:
    '<path d="M4 4l8 8"/><path d="M12 4l-8 8"/>',
  trash:
    '<path d="M3 4.5h10"/><path d="M5.5 4.5V3h5v1.5"/><path d="M4.5 4.5l.6 8.5h5.8l.6-8.5"/>',
  pause:
    '<rect x="4" y="3" width="2.8" height="10" rx="0.6"/><rect x="9.2" y="3" width="2.8" height="10" rx="0.6"/>',
  download:
    '<path d="M8 2.5v7.5"/><path d="M5 7.5L8 10.5l3-3"/><path d="M3 13h10"/>',
  "volume-on":
    '<path d="M2.5 6.2h2.6l3.2-2.7v9L5.1 9.8H2.5z"/><path d="M10.8 5.6a3.4 3.4 0 0 1 0 4.8"/><path d="M12.8 4a5.6 5.6 0 0 1 0 8"/>',
  "volume-off":
    '<path d="M2.5 6.2h2.6l3.2-2.7v9L5.1 9.8H2.5z"/><path d="M10.5 6l3.5 4"/><path d="M14 6l-3.5 4"/>',
  sun:
    '<circle cx="8" cy="8" r="2.8"/><path d="M8 2v1.4M8 12.6V14M2 8h1.4M12.6 8H14M3.8 3.8l1 1M11.2 11.2l1 1M12.2 3.8l-1 1M4.8 11.2l-1 1"/>',
  cloud:
    '<path d="M4.6 12h7.2a2.4 2.4 0 0 0 .3-4.8A3.6 3.6 0 0 0 5.3 6 2.8 2.8 0 0 0 4.6 12z"/>',
  rain:
    '<path d="M4.5 9.5h7a2.2 2.2 0 0 0 .2-4.4A3.3 3.3 0 0 0 5.3 4a2.6 2.6 0 0 0-.8 5.5z"/><path d="M5.5 11.5l-.8 2M8.5 11.5l-.8 2M11.5 11.5l-.8 2"/>',
  flag:
    '<path d="M3.5 13.5v-11"/><path d="M3.5 3h8.5l-1.8 2.8L12 8.5H3.5"/>',
  compass:
    '<circle cx="8" cy="8" r="5.5"/><path d="M10.4 5.6L9 9l-3.4 1.4L7 7l3.4-1.4z"/>',
};

export function iconSvg(name) {
  const inner = ICON_PATHS[name] || "";
  return `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}

export function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    el.innerHTML = iconSvg(el.dataset.icon);
  });
}
