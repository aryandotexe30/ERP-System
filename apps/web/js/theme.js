// Runs before the first paint, so the page never flashes the other theme.
document.documentElement.dataset.theme = localStorage.getItem("erp_theme") || "light";
