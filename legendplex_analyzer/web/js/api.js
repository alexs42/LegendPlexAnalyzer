// Requests to the local server. Access works without cookies: the address printed in the terminal carries a
// one-use code after "#code="; the page exchanges it once for the token of this launch (POST /api/access), keeps
// the token in memory and in sessionStorage (so that a reload works) and sends it in the header X-LPA-Token with
// every request below /api, downloads and streams included. A request without a valid token is answered with 401;
// the page then asks for a new address (see `access`).
import { signal } from "./lib.js";

const BASE = "/api";
const KEY = "lpa-token";
const HEADER = "X-LPA-Token";

let token = null;
try { token = sessionStorage.getItem(KEY); } catch (e) { token = null; }

/** Why the page cannot reach the server: null, "missing" (no token, or the token of an earlier launch) or "used". */
export const access = signal(null);

export class ApiError extends Error {
  constructor(status, detail, body) {
    super(typeof detail === "string" ? detail : `The server answered with status ${status}.`);
    this.status = status;
    this.body = body;
  }
}

function setToken(t) {
  token = t;
  try { if (t) sessionStorage.setItem(KEY, t); else sessionStorage.removeItem(KEY); } catch (e) { /* private mode */ }
}

/**
 * Exchange the one-use code of the address for the token. The code is removed from the address first, so that it
 * never stays in the history or in a bookmark. Returns true when the page holds a token afterwards.
 */
export async function startAccess() {
  const m = /(?:^#|&)code=([^&]+)/.exec(location.hash);
  if (m) {
    history.replaceState(null, "", location.pathname + location.search);
    let res;
    try {
      res = await fetch(`${BASE}/access`, { method: "POST", credentials: "omit", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: decodeURIComponent(m[1]) }) });
    } catch (e) {
      access.value = "missing";
      return false;
    }
    if (res.ok) {
      const data = await res.json();
      setToken(data.token);
      access.value = null;
      return true;
    }
    // a used or unknown code: a token kept from earlier in this tab may still be valid
    if (!token) { access.value = "used"; return false; }
  }
  if (!token) { access.value = "missing"; return false; }
  return true;
}

/** fetch below /api with the token. A 401 answer marks the access as missing, so that the page asks for a new address. */
export async function apiFetch(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (token) headers[HEADER] = token;
  let res;
  try {
    res = await fetch(`${BASE}${path}`, { ...opts, headers, credentials: "omit" });
  } catch (e) {
    throw new ApiError(0, "network");
  }
  if (res.status === 401) {
    setToken(null);
    access.value = "missing";
  }
  return res;
}

async function request(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await apiFetch(path, opts);
  const type = res.headers.get("content-type") || "";
  const data = type.includes("json") ? await res.json() : await res.arrayBuffer();
  if (!res.ok) throw new ApiError(res.status, data && data.detail, data);
  return data;
}

export const getJSON = (p) => request("GET", p);
export const postJSON = (p, b) => request("POST", p, b ?? {});
export const putJSON = (p, b) => request("PUT", p, b ?? {});
export const getBinary = (p) => request("GET", p);

/** Send a form (files) and read the JSON answer. */
export async function postForm(path, form) {
  const res = await apiFetch(path, { method: "POST", body: form });
  const type = res.headers.get("content-type") || "";
  const data = type.includes("json") ? await res.json() : null;
  if (!res.ok) throw new ApiError(res.status, data && data.detail, data);
  return data;
}

/** File name from a Content-Disposition header, or null. */
function fileNameOf(res) {
  const cd = res.headers.get("content-disposition") || "";
  const star = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(cd);
  if (star) { try { return decodeURIComponent(star[1].trim().replace(/^"|"$/g, "")); } catch (e) { /* fall through */ } }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(cd);
  return plain ? plain[1].trim() : null;
}

/**
 * Download a file from the server: fetched with the token, then saved from a blob. `fallbackName` is used when the
 * server does not name the file.
 */
export async function download(path, fallbackName) {
  const res = await apiFetch(path);
  if (!res.ok) {
    let detail = null;
    try { detail = (await res.json()).detail; } catch (e) { /* not JSON */ }
    throw new ApiError(res.status, detail);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileNameOf(res) || fallbackName || "download";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

/** Decode a binary frame (see server/events.py): uint32 header length, JSON header, then aligned planes. */
export function decodeFrame(buf) {
  const dv = new DataView(buf);
  const hlen = dv.getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hlen)));
  const start = 4 + hlen;
  const wells = {};
  const fields = header.fields;
  for (const w of header.wells) {
    const e = { well: w.well, n: w.n, nTotal: w.n_total ?? w.n };
    fields.forEach((f, k) => { e[f] = new Float32Array(buf, start + w.offset + k * w.n * 4, w.n); });
    wells[w.well] = e;
  }
  return { header, wells };
}
