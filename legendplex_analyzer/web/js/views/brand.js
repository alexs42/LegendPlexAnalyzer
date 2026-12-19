import { html } from "../lib.js";
import { T } from "../lang.js";

export function BrandMark() {
  return html`<img class="brand-mark" src="img/stanic-mark.webp" width="36" height="36" alt="" />`;
}

export function Wordmark() {
  return html`<${BrandMark} /><span class="brand-words">${T.wordmark} · ${T.app}</span>`;
}

/** The title bar before a session is open. */
export function BrandBar({ children }) {
  return html`<header class="topbar start-top">
    <span class="brand-name"><${Wordmark} /></span>
    ${children}
  </header>`;
}
