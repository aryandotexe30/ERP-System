// Files travel as base64 inside JSON, the same way in the app and in the portals.
import { html } from "/js/ui.js";

export const MAX_FILE = 15 * 1024 * 1024;
const PICTURES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const TEXTS = ["text/plain", "text/csv"];

export const size = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)}\u00a0MB` : `${Math.max(1, Math.round(n / 1024))}\u00a0KB`);

/** { filename, content_base64 } for the API. */
export async function readFile(file, limit = MAX_FILE) {
  if (!file) throw new Error("Choose a file");
  if (file.size > limit) throw new Error(`${file.name} is larger than ${limit / 1048576} MB`);
  const url = await new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result);
    reader.onerror = () => fail(new Error(`${file.name} could not be read`));
    reader.readAsDataURL(file);
  });
  return { filename: file.name, content_base64: url.slice(url.indexOf(",") + 1) };
}

const toBytes = (file) => Uint8Array.from(atob(file.content_base64), (c) => c.charCodeAt(0));

export function saveFile(file) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([toBytes(file)], { type: "application/octet-stream" }));
  link.download = file.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

export const canPreview = (type) => (type === "application/pdf" && navigator.pdfViewerEnabled !== false) || PICTURES.includes(type) || TEXTS.includes(type);

/** Only kinds that cannot run anything are shown in the page. Everything else is downloaded. */
export function previewFile(file) {
  const type = file.content_type;
  if (TEXTS.includes(type)) return html`<pre class="preview-text">${new TextDecoder().decode(toBytes(file)).slice(0, 20000)}</pre>`;
  const url = URL.createObjectURL(new Blob([toBytes(file)], { type }));
  setTimeout(() => URL.revokeObjectURL(url), 600000);
  if (PICTURES.includes(type)) return html`<img class="preview" src="${url}" alt="${file.filename}">`;
  return html`<iframe class="preview" src="${url}" title="${file.filename}"></iframe>`;
}
