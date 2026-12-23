// PHX UI (ADR-310): the site-builder contract (CONTRACTS_2026-11-05) as one typed API with two
// implementations. `createSitesApi()` is the single switch: the native shell gets the real one
// (allowlisted proxy routes), a plain browser or any page opened with ?mock gets the in-memory mock.

import { createTauriTransport, nativeShellAvailable } from './tauri';
import type { Transport } from './core';
import { SITE_CSS } from './siteCss';

export type SiteKind = 'landing' | 'portfolio' | 'business';
export type SectionKind = 'hero' | 'features' | 'gallery' | 'testimonials' | 'pricing' | 'contact' | 'footer';
export type Section = { id: string; kind: SectionKind; layout: 'a' | 'b' | 'c'; title: string; body: string; items?: { title: string; body: string }[]; image: string | null };
export type SiteSpec = { id: string; name: string; type: SiteKind; theme: { primary: string; bg: string; text: string; font: 'serif' | 'sans' | 'mono' | 'display' }; sections: Section[] };
export type Phase = 'planning' | 'spec' | 'render' | 'ready';
export const PHASES: readonly Phase[] = ['planning', 'spec', 'render', 'ready'];
export type SiteSummary = { id: string; name: string; type: SiteKind; head: number; max: number; updated_at: string };
export type AgentStep = { id: string; name: string; state: 'idle' | 'working' | 'done'; note: string };
export type SiteState = { id: string; name: string; type: SiteKind; status: 'building' | 'ready' | 'failed'; phase: Phase; head: number; max: number; spec?: SiteSpec; error?: string; message?: string; agents?: AgentStep[] };
export type CommandOutcome = { kind: 'site' | 'mission'; site_id?: string; mission_id?: string; message: string };
export type TrustState = { enabled: boolean; since: string | null; allow: string[]; deny: string[] };

export interface SitesApi {
  readonly kind: 'mock' | 'real';
  list(): Promise<SiteSummary[]>;
  get(id: string): Promise<SiteState>;
  command(text: string, activeSiteId?: string): Promise<CommandOutcome>;
  edit(id: string, instruction: string, sectionId?: string): Promise<SiteState>;
  undo(id: string): Promise<SiteState>;
  redo(id: string): Promise<SiteState>;
  trust(): Promise<TrustState>;
  setTrust(enabled: boolean): Promise<TrustState>;
  voice(): Promise<string | undefined>;
  /** Voice-first: the HUD starts the wake-phrase listener itself; the user never clicks a mic. */
  startVoice(): Promise<void>;
}

// ---- rendering (client side: the srcdoc inherits the shell CSP, so style lives in a CSSOM sheet) ----
const esc = (value: unknown) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);
const FONTS = {
  serif: "'Iowan Old Style','Palatino Linotype',Palatino,Georgia,serif",
  sans: "'Inter','Segoe UI Variable Text','Segoe UI',system-ui,-apple-system,sans-serif",
  mono: "ui-monospace,'Cascadia Code',Consolas,'SF Mono',Menlo,monospace",
  display: "'Segoe UI Variable Display','Avenir Next','Trebuchet MS',system-ui,sans-serif",
};
const HEX = /^#[0-9a-fA-F]{6}$/;
const hex = (value: string, fallback: string) => (HEX.test(value) ? value : fallback);
const CTA = { landing: 'Get started', portfolio: 'See the work', business: 'Contact us' };
const NAV: Record<string, string> = { features: 'Features', gallery: 'Gallery', testimonials: 'Reviews', pricing: 'Pricing', contact: 'Contact' };
const luminance = (color: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => { const c = parseInt(color.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

/** The same page as phoenix/sites/render.py. No inline style: the shell CSP blocks it in the preview. */
export function renderSite(spec: SiteSpec): { css: string; body: string } {
  const { primary, bg, text, font } = spec.theme;
  const p = hex(primary, '#ff6a2b');
  const css = `:root{--p:${p};--bg:${hex(bg, '#111111')};--tx:${hex(text, '#f4f4f4')};--onp:${luminance(p) < 0.4 ? '#ffffff' : '#111111'};--p2:oklch(from var(--p) l c calc(h - 45));--font:${FONTS[font] ?? FONTS.sans};--mut:color-mix(in srgb,var(--tx) 64%,var(--bg));--line:color-mix(in srgb,var(--tx) 13%,var(--bg));--surf:color-mix(in srgb,var(--tx) 5%,var(--bg))}${SITE_CSS}
[data-section-id]{cursor:pointer}[data-section-id]:hover{outline:1px dashed #22d3ee88;outline-offset:-2px}.phx-selected{outline:2px solid #22d3ee!important;outline-offset:-2px}`;
  type Item = { title: string; body: string };
  const card = (i: Item, cls = 'card') => `<div class="${cls}"><h3>${esc(i.title)}</h3><p>${esc(i.body)}</p></div>`;
  const quote = (i: Item, cls: string) => `<blockquote class="${cls}"><p>${esc(i.body)}</p><cite>${esc(i.title)}</cite></blockquote>`;
  const middle = spec.sections.slice(1, -1);
  const inner = (s: Section): string => {
    const items = s.items ?? [], b = s.layout === 'b', c = s.layout === 'c';
    const lead = s.body ? `<p class="lead">${esc(s.body)}</p>` : '';
    const head = `<h2>${esc(s.title)}</h2>${lead}`;
    const grid = (cells: string) => `<div class="grid">${cells}</div>`;
    switch (s.kind) {
      case 'hero': {
        const same = s.title.trim().toLowerCase() === spec.name.trim().toLowerCase();
        let main = `${same ? '' : `<span class="eyebrow">${esc(spec.name)}</span>`}<h1>${esc(s.title)}</h1>${lead}<a class="btn" href="#${esc(spec.sections[1]?.id)}">${CTA[spec.type]}</a>`;
        if (b) main = `<div class="split"><div>${main}</div><div class="vis"></div></div>`;
        const links = middle.slice(0, 4).map((m) => `<a href="#${esc(m.id)}">${NAV[m.kind]}</a>`).join('');
        const words = [spec.name, ...middle.flatMap((m) => (m.items ?? []).map((i) => i.title).filter(Boolean))].slice(0, 8);
        const run = words.map((w) => `<span>${esc(w)}</span>`).join('').repeat(4);
        return `<nav class="nav"><b>${esc(spec.name)}</b>${links}</nav><div class="hero-in">${main}</div><div class="marquee" aria-hidden="true"><div>${run}</div></div>`;
      }
      case 'features':
        if (b) return `${head}<div class="rows">${items.map((i, n) => `<div><span class="n">${String(n + 1).padStart(2, '0')}</span><h3>${esc(i.title)}</h3><p>${esc(i.body)}</p></div>`).join('')}</div>`;
        return c ? `${head}<div class="bento">${items.map((i) => card(i)).join('')}</div>` : head + grid(items.map((i) => card(i)).join(''));
      case 'gallery': {
        const tiles = items.length ? items : Array.from({ length: 6 }, () => ({ title: '', body: '' }));
        return `${head}<div class="tiles">${tiles.map((i) => `<div class="tile">${i.title ? `<span>${esc(i.title)}</span>` : ''}</div>`).join('')}</div>`;
      }
      case 'testimonials':
        if (b && items[0]) return `<h2>${esc(s.title)}</h2><p class="big">${esc(items[0].body)}</p><p class="mut">${esc(items[0].title)}</p>${grid(items.slice(1).map((i) => quote(i, 'quote card')).join(''))}`;
        return c ? `${head}<div class="stack">${items.map((i) => quote(i, 'quote')).join('')}</div>` : head + grid(items.map((i) => quote(i, 'quote card')).join(''));
      case 'pricing': {
        if (b) return `${head}<div class="rows tiers">${items.map((i) => `<div><h3>${esc(i.title)}</h3><p>${esc(i.body)}</p></div>`).join('')}</div>`;
        const hot = !c && items.length > 2 ? Math.floor(items.length / 2) : 0;
        return head + grid(items.map((i, n) => card(i, n === hot ? 'card tier hot' : 'card tier')).join(''));
      }
      case 'contact': {
        const info = items.length ? `<div class="info">${items.map((i) => `<p><b>${esc(i.title)}</b>${esc(i.body)}</p>`).join('')}</div>` : '';
        if (b) return `<div class="split"><div>${head}${info}</div><div>${['Name', 'Email', 'Message'].map((f) => `<span class="field">${f}</span>`).join('')}</div></div>`;
        const btn = `<a class="btn" href="#">${CTA.business}</a>`;
        return c ? `<div class="band">${head}${btn}</div>` : head + info + btn;
      }
      default:
        if (b) return `<b>${esc(spec.name)}</b><p>${esc(s.body)}</p><div class="fcols">${items.map((i) => `<div><b>${esc(i.title)}</b><p>${esc(i.body)}</p></div>`).join('')}</div>`;
        return c ? `<p class="word">${esc(spec.name)}</p><p>${esc(s.body)}</p>` : `<p><b>${esc(spec.name)}</b> &middot; ${esc(s.body)}</p>`;
    }
  };
  const sections = spec.sections.map((s) => {
    const tag = s.kind === 'footer' ? 'footer' : 'section', id = esc(s.id);
    // The preview has no access to the site's image files: it names the picture instead.
    const img = s.image ? `<div class="fig"><p class="field">${esc(s.image)}</p></div>` : '';
    return `<${tag} class="sec k-${s.kind} l-${s.layout}" id="${id}" data-section-id="${id}">${inner(s)}${img}</${tag}>`;
  }).join('');
  return { css, body: `<div class="t-${spec.type} f-${font}">${sections}</div>` };
}

// ---- mock (in-memory; mirrors the contract incl. phases, versions, undo/redo) ----
const KEYWORDS: [RegExp, Partial<SiteSpec['theme']>][] = [
  [/bak|cafe|coffee|food|restaurant/i, { primary: '#d98a3d', bg: '#1a120b', text: '#f6ead9', font: 'serif' }],
  [/photo|art|portfolio|design/i, { primary: '#e8e8e8', bg: '#0c0c0c', text: '#f2f2f2', font: 'display' }],
  [/tech|app|saas|code|dev/i, { primary: '#2ee6ff', bg: '#071014', text: '#e6f7fb', font: 'mono' }],
];
const COLORS: Record<string, string> = { red: '#e5372b', orange: '#ff6a2b', blue: '#2f7bff', green: '#2ea36b', purple: '#8a5cf0', cyan: '#2ee6ff', yellow: '#f2c230', pink: '#e8509b', white: '#f2f2f2', black: '#0a0a0a' };
const slug = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'site';

function mockSpec(id: string, prompt: string): SiteSpec {
  const theme = { primary: '#ff6a2b', bg: '#0d0d10', text: '#f4f4f4', font: 'sans' as const, ...(KEYWORDS.find(([re]) => re.test(prompt))?.[1] ?? {}) };
  const name = (prompt.match(/(?:for|called|named)\s+(?:a |an |the |my )?([a-z0-9' -]{2,30})/i)?.[1] ?? 'New project').trim().replace(/\b\w/g, (c) => c.toUpperCase());
  const item = (t: string, b: string) => ({ title: t, body: b });
  return {
    id, name, type: /portfolio/i.test(prompt) ? 'portfolio' : /business|shop|store/i.test(prompt) ? 'business' : 'landing', theme,
    sections: [
      { id: 's1', kind: 'hero', layout: 'a', title: name, body: 'A fresh start, built in seconds on your own machine.', image: null },
      { id: 's2', kind: 'features', layout: 'a', title: 'What we do', body: 'Three things we care about.', items: [item('Craft', 'Made with care.'), item('Speed', 'Ready when you are.'), item('Trust', 'Local and private.')], image: null },
      { id: 's3', kind: 'testimonials', layout: 'b', title: 'Kind words', body: 'Placeholder feedback to replace.', items: [item('A. Customer', 'Exactly what I needed.')], image: null },
      { id: 's4', kind: 'contact', layout: 'c', title: 'Say hello', body: 'Tell us about your project.', image: null },
      { id: 's5', kind: 'footer', layout: 'a', title: name, body: 'All rights reserved.', image: null },
    ],
  };
}

type MockSite = { spec: SiteSpec; versions: SiteSpec[]; head: number; phase: Phase; status: SiteState['status']; updated: string; t0: number };

export function createMockSitesApi(): SitesApi {
  const sites = new Map<string, MockSite>();
  let trust: TrustState = { enabled: false, since: null, allow: [], deny: ['system folders', 'secrets', 'browser profiles'] };
  const phaseOf = (s: MockSite): Phase => { const age = Date.now() - s.t0; return age < 1200 ? 'planning' : age < 2600 ? 'spec' : age < 3600 ? 'render' : 'ready'; };
  const state = (s: MockSite, message?: string): SiteState => {
    const phase = phaseOf(s);
    return { id: s.spec.id, name: s.spec.name, type: s.spec.type, status: phase === 'ready' ? 'ready' : 'building', phase, head: s.head, max: s.versions.length, spec: phase === 'ready' ? s.versions[s.head - 1] : undefined, message };
  };
  const need = (id: string) => { const s = sites.get(id); if (!s) throw new Error('no such site'); return s; };
  const push = (s: MockSite, spec: SiteSpec) => { s.versions = [...s.versions.slice(0, s.head), spec]; s.head = s.versions.length; s.updated = new Date().toISOString(); s.t0 = Date.now() - 2600; };
  const create = (prompt: string) => {
    let id = slug(mockSpec('x', prompt).name), n = 1;
    while (sites.has(id)) id = `${slug(mockSpec('x', prompt).name)}-${++n}`;
    const spec = mockSpec(id, prompt);
    sites.set(id, { spec, versions: [spec], head: 1, phase: 'planning', status: 'building', updated: new Date().toISOString(), t0: Date.now() });
    return id;
  };
  const edit = (id: string, instruction: string, sectionId?: string): SiteState => {
    const s = need(id), cur = structuredClone(s.versions[s.head - 1]!);
    const color = Object.keys(COLORS).find((c) => new RegExp(`\\b${c}\\b`, 'i').test(instruction));
    const font = (['serif', 'sans', 'mono', 'display'] as const).find((f) => new RegExp(`\\b${f}\\b`, 'i').test(instruction));
    const quoted = instruction.match(/(?:to|say|says|reads?)\s+"?([^"]+?)"?\s*$/i)?.[1];
    const target = cur.sections.find((x) => x.id === sectionId);
    if (/remove|delete/i.test(instruction) && target && target.kind !== 'hero' && target.kind !== 'footer' && cur.sections.length > 3) cur.sections = cur.sections.filter((x) => x !== target);
    else if (color) cur.theme.primary = COLORS[color] ?? cur.theme.primary;
    else if (font) cur.theme.font = font;
    else if (target && quoted) target[/body|text|paragraph/i.test(instruction) ? 'body' : 'title'] = quoted.slice(0, 200);
    else return state(s, 'Edit rejected: say which section and what text, a colour, or a font.');
    push(s, cur);
    return state(s, 'Edited.');
  };
  const step = (id: string, d: 1 | -1) => {
    const s = need(id), next = s.head + d;
    if (next < 1 || next > s.versions.length) return state(s, d < 0 ? 'Nothing to undo.' : 'Nothing to redo.');
    s.head = next; s.updated = new Date().toISOString();
    return state(s);
  };
  return {
    kind: 'mock',
    async list() { return [...sites.values()].map((s) => ({ id: s.spec.id, name: s.spec.name, type: s.spec.type, head: s.head, max: s.versions.length, updated_at: s.updated })); },
    async get(id) { return state(need(id)); },
    async command(text, active) {
      const t = text.trim();
      if (/^(design|build|make|create)\b.*\b(website|site|landing|portfolio)\b/i.test(t)) return { kind: 'site', site_id: create(t), message: 'Building your site.' };
      const open = t.match(/^open (?:my )?(.+?)(?: site)?$/i);
      const found = open && [...sites.values()].find((s) => s.spec.name.toLowerCase().includes((open[1] ?? "").toLowerCase()));
      if (found) return { kind: 'site', site_id: found.spec.id, message: `Opened ${found.spec.name}.` };
      if (active && /^undo\b/i.test(t)) return { kind: 'site', site_id: active, message: step(active, -1).message ?? 'Undone.' };
      if (active && /^redo\b/i.test(t)) return { kind: 'site', site_id: active, message: step(active, 1).message ?? 'Redone.' };
      if (active && (/^(change|set|make|add|remove|delete|rename|use|swap)\b/i.test(t) || /\b(section|title|color|colour|font|theme)\b/i.test(t))) return { kind: 'site', site_id: active, message: edit(active, t).message ?? 'Edited.' };
      return { kind: 'mission', mission_id: crypto.randomUUID(), message: '[mock] This would go to the mission path.' };
    },
    async edit(id, instruction, sectionId) { return edit(id, instruction, sectionId); },
    async undo(id) { return step(id, -1); },
    async redo(id) { return step(id, 1); },
    async trust() { return trust; },
    async setTrust(enabled) { trust = { ...trust, enabled, since: enabled ? new Date().toISOString() : null, allow: enabled ? ['P1', 'P2', 'P3 (trust_mode)'] : [] }; return trust; },
    async voice() { return undefined; },
    async startVoice() {},
  };
}

// ---- real (proxy routes; ids are slugs) ----
function real(transport: Transport): SitesApi {
  async function call<T>(method: 'GET' | 'POST', path: string, body?: Record<string, unknown>): Promise<T> {
    const result = await transport.request(method, path, body);
    if (result.status >= 400 || result.body === null || typeof result.body !== 'object') {
      const detail = (result.body as { detail?: unknown } | null)?.detail;
      throw new Error(typeof detail === 'string' ? detail : `request failed (${result.status})`);
    }
    return result.body as T;
  }
  const id = (value: string) => encodeURIComponent(value);
  return {
    kind: 'real',
    list: () => call('GET', '/sites'),
    get: (s) => call('GET', `/sites/${id(s)}`),
    command: (text, active) => call('POST', '/command', { text, ...(active ? { active_site_id: active } : {}) }),
    edit: (s, instruction, sectionId) => call('POST', `/sites/${id(s)}/edit`, { instruction, ...(sectionId ? { section_id: sectionId } : {}) }),
    undo: (s) => call('POST', `/sites/${id(s)}/undo`),
    redo: (s) => call('POST', `/sites/${id(s)}/redo`),
    trust: () => call('GET', '/trust'),
    setTrust: (enabled) => call('POST', '/trust', { enabled }),
    voice: async () => { try { return (await call<{ state?: string }>('GET', '/voice/status')).state; } catch { return undefined; } },
    startVoice: async () => { try { await call('POST', '/voice/start'); } catch { /* fail soft: the typed bar still works */ } },
  };
}

/** The one switch: mock in a plain browser (or with ?mock), real inside the native shell. */
export function createSitesApi(): SitesApi {
  const forceMock = new URLSearchParams(window.location.search).has('mock');
  return nativeShellAvailable() && !forceMock ? real(createTauriTransport()) : createMockSitesApi();
}
