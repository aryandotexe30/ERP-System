// Line icons on a 24-unit grid, drawn with the current text colour.
const PATHS = {
  home: '<path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z"/>',
  wallet: '<path d="M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M8 3v18M12 8h4M12 12h4"/>',
  boxes: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9M8 5.2l8 4.6"/>',
  truck: '<path d="M3 6h11v11H3zM14 10h4l3 3.5V17h-7z"/><circle cx="7.5" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
  sales: '<path d="M4 4h7l9 9-7 7-9-9z"/><circle cx="8" cy="8" r="1.3"/>',
  counter: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
  factory: '<path d="M3 21V10l6 4v-4l6 4V4h5v17z"/><path d="M7 17.5h2M12 17.5h2"/>',
  tablet: '<rect x="4" y="4" width="16" height="12" rx="1.5"/><path d="M9 20h6M12 16v4M8.5 10l2.5 2.5L15.5 8"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  check: '<path d="M4 12.5l5 5L20 6.5"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.2 7.7-8 9-4.800-1.300-8-4.500-8-9V6z"/><path d="M8.500 12l2.500 2.500 4.500-5"/>',
  users: '<circle cx="9" cy="8" r="3.500"/><path d="M3 20c0-3.500 2.500-6 6-6s6 2.500 6 6M16 4.800a3.500 3.500 0 0 1 0 6.400M18 14.500c1.900.900 3 2.900 3 5.500"/>',
  tasks: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 9.500l1.500 1.500L12 8.500M14.500 10H17M8 15.500l1.500 1.500 2.500-2.500M14.500 16H17"/>',
  wrench: '<path d="M14.500 6.500a4 4 0 0 1 5-1l-2.700 2.700 1 2 2 .8L21 9.500a4.200 4.200 0 0 1-6 4L8 20.500a2 2 0 0 1-3-3l7-7a4 4 0 0 1 2.500-4z"/>',
  report: '<path d="M4 20h16M7 20v-7M12 20V5M17 20v-10"/>',
  folder: '<path d="M3 6a1 1 0 0 1 1-1h5l2 3h8a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
  search: '<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  moon: '<path d="M20 14.500A8.500 8.500 0 0 1 9.500 4 8.500 8.500 0 1 0 20 14.500z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600L7 7M17 17l1.400 1.400M5.600 18.400L7 17M17 7l1.400-1.400"/>',
  logout: '<path d="M14 4H5v16h9M10 12h11M17.500 8.500L21 12l-3.500 3.500"/>',
  alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.500M12 17v.3"/>',
  clock: '<circle cx="12" cy="12" r="8.500"/><path d="M12 7v5l3.500 2"/>',
  print: '<path d="M7 9V3h10v6M7 17H4V9h16v8h-3"/><path d="M7 14h10v7H7z"/>',
  download: '<path d="M12 4v11M7.500 11l4.500 4.500 4.500-4.500M4 20h16"/>',
  chat: '<path d="M4 5h16v11H10l-5 4v-4H4z"/>',
  dot: '<circle cx="12" cy="12" r="8"/>',
};

// Names used in module manifests that stand for one of the icons above.
const SAME_AS = { chart: "home", "shopping-cart": "sales", cart: "sales", box: "boxes", people: "users", clipboard: "tasks", kanban: "tasks", tool: "wrench", support: "wrench", file: "folder", "check-circle": "shield", quality: "shield", car: "truck" };

export function iconMarkup(name) {
  const path = PATHS[name] || PATHS[SAME_AS[name]] || PATHS.dot;
  return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
}
