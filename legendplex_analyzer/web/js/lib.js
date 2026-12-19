// One place that brings the vendored libraries together, so that every view imports from here.
import { h } from "../vendor/preact.mjs";
import htm from "../vendor/htm.mjs";

export { h, render, Fragment, createContext } from "../vendor/preact.mjs";
export { useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useContext, useId } from "../vendor/preact-hooks.mjs";
export { signal, computed, effect, batch, untracked, useSignal, useComputed, useSignalEffect } from "../vendor/preact-signals.mjs";

export const html = htm.bind(h);
