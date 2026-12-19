// Attachments live with the plate. Only an explicit request includes the checked files.
import { html, useState, useEffect, useLayoutEffect, useRef } from "../lib.js";
import { T } from "../lang.js";
import { getJSON, postForm, apiFetch } from "../api.js";
import { sessionId } from "../store.js";

const words = T.documents;

export function sourceText(d) {
  return words.source(d.name, d.unit, d.page, d.picture);
}

function Reading({ doc, close }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return html`<dialog ref=${ref} class="dialog doc-reading" aria-label=${doc.name} onCancel=${close}>
    <div class="dialog-head"><h2>${doc.name}</h2><button class="btn" onClick=${close}>${words.close}</button></div>
    <div class="dialog-body" tabindex="0">
      <p class="muted">${doc.direct ? words.direct : words.local}</p>
      ${doc.kind === "docx" ? html`<p>${words.breaks}</p>` : null}
      ${doc.pages.map((p, i) => html`<section>
        <h3>${words.page(doc.unit, i + 1)}${p.title ? " · " + p.title : ""}</h3>
        ${p.text.trim() ? html`<pre>${p.text}</pre>` : null}
        ${p.tables.map((rows) => html`<div class="doc-table" tabindex="0"><table><tbody>
          ${rows.map((r) => html`<tr>${r.map((v) => html`<td>${v}</td>`)}</tr>`)}
        </tbody></table></div>`)}
        ${p.images.map((png, n) => html`<img src=${"data:image/png;base64," + png} alt=${words.page("picture", n + 1)} />`)}
      </section>`)}
    </div>
  </dialog>`;
}

export function useDocuments({ ready, outside, busy, propose }) {
  const id = sessionId.value;
  const path = `/sessions/${id}/assistant/documents`;
  const picker = useRef(null);
  const [files, setFiles] = useState([]);
  const [omitted, setOmitted] = useState([]);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [doc, setDoc] = useState(null);
  const [drag, setDrag] = useState(false);
  const version = useRef(0);
  useEffect(() => {
    const n = ++version.current;
    setFiles([]); setDoc(null); setOmitted([]); setError(""); setWorking(false);
    if (id) getJSON(path).then((r) => {
      if (version.current === n) setFiles(r.documents || []);
    }).catch((e) => { if (version.current === n) setError(e.message); });
  }, [id]);
  const action = async (fn) => {
    if (working) return;
    const n = ++version.current;
    setWorking(true);
    setError("");
    try {
      const r = await fn();
      if (n === version.current) {
        if (r.pages) setDoc(r);
        else setFiles(r.documents);
      }
    } catch (e) {
      if (n === version.current) setError(e.message);
    } finally {
      if (n === version.current) setWorking(false);
    }
  };
  const upload = (list) => {
    const incoming = Array.from(list);
    if (incoming.length) action(async () => {
      let r;
      for (const f of incoming) {
        if (sessionId.value !== id) break;
        if (f.size > 12 * 1024 * 1024) throw new Error(words.tooBig);
        const body = new FormData();
        body.append("file", f);
        r = await postForm(path + "?report=true", body);
        if (r.rejected) throw new Error(r.rejected);
        if (sessionId.value === id) setFiles(r.documents);
      }
      return r;
    });
  };
  const drop = {
    onDragOver(e) {
      if (!e.dataTransfer.types.includes("Files")) return;
      e.preventDefault(); e.stopPropagation(); setDrag(true);
    },
    onDragLeave(e) { if (!e.currentTarget.contains(e.relatedTarget)) setDrag(false); },
    onDrop(e) {
      e.preventDefault(); e.stopPropagation(); setDrag(false);
      upload(e.dataTransfer.files);
    },
  };
  const remove = (d) => action(async () => {
    const r = await apiFetch(path + "/" + d.id, { method: "DELETE" });
    if (!r.ok) throw new Error(words.removeError);
    return r.json();
  });
  const selected = files.filter((d) => !omitted.includes(d.id));
  const direct = selected.length && selected.every((d) => d.direct);
  const tray = html`<section class="doc-tray" aria-label=${words.heading}>
    <div class="doc-actions">
      <input type="file" hidden multiple ref=${picker} accept=".pdf,.docx,.pptx,.xlsx,.csv,.png,.jpeg,.jpg,.doc,.xls,.ppt"
        onChange=${(e) => { upload(e.target.files); e.target.value = ""; }} />
      <button class="btn attach-doc" disabled=${working} onClick=${() => picker.current.click()}>
        <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m15 9-7 7a4 4 0 0 1-5.6-5.6l8-8a3 3 0 0 1 4.2 4.2l-7 7a1.5 1.5 0 0 1-2.1-2.1l6-6" /></svg>
        ${words.attach}</button>
      ${files.length ? html`<button class="btn primary assist-btn propose-doc"
        disabled=${working || busy || !selected.length || (!ready && !direct)}
        onClick=${() => propose(selected.map((d) => d.id))}>${words.propose}</button>`
        : html`<span class="muted">${words.drop}</span>`}
    </div>
    ${working ? html`<span role="status">${words.reading}</span>` : null}
    ${error ? html`<p class="error-text" role="alert">${error}</p>` : null}
    ${files.length ? html`<div class="doc-list">${files.map((d) => html`<div class="doc-row" key=${d.id}>
      <input type="checkbox" checked=${!omitted.includes(d.id)} aria-label=${words.select(d.name)}
        onChange=${(e) => setOmitted(e.target.checked ? omitted.filter((v) => v !== d.id) : [...omitted, d.id])} />
      <button class="doc-open" onClick=${() => action(() => getJSON(path + "/" + d.id))} title=${words.inspect}>
        <strong>${d.name}</strong><span>${words.info(d.kind, d.count, d.unit)}</span>
      </button>
      <button class="btn quiet small-btn" disabled=${working || busy} onClick=${() => remove(d)}
        aria-label=${words.removeFile(d.name)}>${words.remove}</button>
    </div>`)}</div>` : null}
    ${selected.length ? html`<p class=${outside && !direct ? "doc-risk" : "muted"}>${direct ? words.direct :
      !ready ? words.connect : outside ? words.risk : words.inspectHint}</p>` : null}
    ${doc ? html`<${Reading} doc=${doc} close=${() => setDoc(null)} />` : null}
  </section>`;
  return { tray, drop, drag, count: files.length };
}
