// What a technician does on a phone: share a position, take a photo, collect a signature.
import { html, icon, openForm } from "/js/ui.js";

/** The phone's position, or nothing when it is refused, slow or not available. Work can start without it. */
export const whereAmI = () => new Promise((done) => {
  if (!navigator.geolocation || !window.isSecureContext) { done({}); return; }
  navigator.geolocation.getCurrentPosition((p) => done({ latitude: p.coords.latitude, longitude: p.coords.longitude }), () => done({}), { timeout: 8000, maximumAge: 60000, enableHighAccuracy: true });
});

/** Pick or take a photo, made small enough to send over a mobile network. */
export const takePhoto = () => new Promise((done, fail) => {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  input.oncancel = () => done(null);
  input.onchange = async () => {
    try {
      const picture = await createImageBitmap(input.files[0], { imageOrientation: "from-image" });
      const scale = Math.min(1, 1600 / Math.max(picture.width, picture.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(picture.width * scale);
      canvas.height = Math.round(picture.height * scale);
      canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
      done(canvas.toDataURL("image/jpeg", 0.8));
    } catch {
      fail(new Error("That picture could not be read. Choose a JPEG or PNG photo."));
    }
  };
  input.click();
});

/** A box to sign in with a finger or the mouse. image() is empty until something is drawn. */
function signaturePad() {
  const box = document.createElement("div");
  box.innerHTML = html`<label>Customer's signature<canvas width="640" height="220" aria-label="Sign here" style="display:block;width:100%;height:auto;margin-top:5px;background:#fff;border:1px solid var(--border-strong);border-radius:8px;touch-action:none;cursor:crosshair"></canvas></label>
    <button type="button" class="btn sm btn-ghost mb-12" data-clear>${icon("close")}Clear</button>`;
  const canvas = box.querySelector("canvas");
  const pen = canvas.getContext("2d");
  Object.assign(pen, { lineWidth: 3, lineCap: "round", lineJoin: "round", strokeStyle: "#111" });
  let drawn = false;
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * canvas.width, ((e.clientY - r.top) / r.height) * canvas.height]; };
  canvas.addEventListener("pointerdown", (e) => { e.preventDefault(); canvas.setPointerCapture(e.pointerId); pen.beginPath(); pen.moveTo(...at(e)); });
  canvas.addEventListener("pointermove", (e) => { if (!canvas.hasPointerCapture(e.pointerId)) return; pen.lineTo(...at(e)); pen.stroke(); drawn = true; });
  box.querySelector("[data-clear]").onclick = () => { pen.clearRect(0, 0, canvas.width, canvas.height); drawn = false; };
  return { box, image: () => (drawn ? canvas.toDataURL("image/png") : "") };
}

/** Finish a job. A customer's job asks for a signature, or why there is none. */
export function finishForm(view, job) {
  const forCustomer = job.cover !== "internal";
  const pad = forCustomer ? signaturePad() : null;
  const dialog = openForm({
    title: `Finish ${job.job_no}`, submit: "Finish job",
    fields: [
      { name: "work_done", label: "What was done", type: "textarea", required: true, wide: true }, { name: "cause", label: "What caused it", wide: true },
      { name: "labour_minutes", label: "Working time, in minutes", type: "number", help: job.visits.length ? "Left empty, the time since arrival is used" : "" },
      ...(job.is_stopped ? [{ name: "running_since", label: "Running again since", type: "datetime-local", help: "Left empty, now" }] : []),
      ...(job.ticket_id ? [{ name: "resolve_ticket", label: `Also mark ${job.ticket_no} as solved`, type: "checkbox", value: true }] : []),
      ...(forCustomer ? [{ name: "signed_by", label: "Name of the person signing", value: job.contact_name }, { name: "unsigned_reason", label: "No signature? Say why" }] : [])],
    onSubmit: async (d) => {
      await view.post(`/jobs/${job.id}/complete`, { ...d, signature: pad?.image() });
      view.toast(`${job.job_no} finished`);
      view.reload();
    },
  });
  if (pad) dialog.querySelector(".error-box").before(pad.box);
}
