/**
 * Saves part of the page as a standalone HTML file that looks the way it does on screen.
 * Every element is copied with the styles the browser actually applied (so colours, spacing
 * and the current light or dark theme carry over). The file needs no stylesheet; one small
 * inline script switches the report tabs, filter chips and dropdown arrows.
 */

// Sizes the browser resolved to pixels for today's window would break the layout at any other width, so the file
// lets the layout work them out again. Icons (SVG) keep theirs because nothing else tells them how big to be.
const SIZE_PROPS = new Set(['width', 'height', 'inline-size', 'block-size', 'perspective-origin', 'transform-origin']);
const GRID_PROPS = ['grid-template-columns', 'grid-template-rows'];
const SKIP_PROPS = new Set(['animation', 'animation-name', 'transition', 'cursor']);
// Inherited properties: a child that matches its parent needs no copy of them.
const INHERITED = new Set([
  'color', 'font-family', 'font-size', 'font-weight', 'font-style', 'font-variant', 'font-stretch', 'font-feature-settings',
  'font-kerning', 'font-variation-settings', 'line-height', 'letter-spacing', 'word-spacing', 'text-align', 'text-transform',
  'text-indent', 'text-shadow', 'white-space', 'word-break', 'overflow-wrap', 'tab-size', 'direction', 'visibility',
  'pointer-events', 'list-style-type', 'list-style-position', 'caret-color', 'fill', 'stroke', 'stroke-width',
  'stroke-linecap', 'stroke-linejoin', '-webkit-text-fill-color', '-webkit-font-smoothing',
]);
// Controls do nothing in a saved file, so they are left out. Tabs and filter chips stay: the file's script drives them.
const SKIP_SELECTOR = '[data-export-skip], button:not([role="tab"]):not([data-export-filter]), input, select, textarea';
const FORM_CONTROLS = new Set(['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA']);

type Defaults = Record<string, string>;
type Baseline = { doc: Document; cache: Map<string, Defaults>; frame: HTMLIFrameElement };

/** A blank document with no app styles: what the browser itself would draw, which is what the saved file starts from. */
function openBaseline(): Baseline {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText = 'position:absolute;visibility:hidden;pointer-events:none;width:0;height:0;border:0';
  document.body.appendChild(frame);
  const doc = frame.contentDocument as Document;
  doc.open();
  doc.write('<!doctype html><html><body></body></html>');
  doc.close();
  return { doc, cache: new Map(), frame };
}

function defaultsFor(el: Element, baseline: Baseline): Defaults {
  const key = `${el.namespaceURI}|${el.tagName}`;
  const cached = baseline.cache.get(key);
  if (cached) return cached;
  const { doc } = baseline;
  const probe = el.namespaceURI && el.namespaceURI !== 'http://www.w3.org/1999/xhtml'
    ? doc.createElementNS(el.namespaceURI, el.tagName.toLowerCase())
    : doc.createElement(el.tagName.toLowerCase());
  doc.body.appendChild(probe);
  const computed = doc.defaultView!.getComputedStyle(probe);
  const out: Defaults = {};
  for (let i = 0; i < computed.length; i += 1) out[computed[i]] = computed.getPropertyValue(computed[i]);
  doc.body.removeChild(probe);
  baseline.cache.set(key, out);
  return out;
}

/** The grid tracks as the stylesheet wrote them (e.g. `repeat(auto-fill, minmax(11rem, 1fr))`), not as pixels. */
function authoredGrid(el: Element, prop: string): string {
  let found = (el as HTMLElement).style?.getPropertyValue(prop) ?? '';
  if (found) return found;
  const visit = (rules: CSSRuleList) => {
    for (const rule of Array.from(rules)) {
      if (rule instanceof CSSStyleRule) {
        try {
          if (el.matches(rule.selectorText)) found = rule.style.getPropertyValue(prop) || found;
        } catch { /* selector the browser cannot match here */ }
      } else if (rule instanceof CSSImportRule) {
        try { if (rule.styleSheet) visit(rule.styleSheet.cssRules); } catch { /* cross-origin sheet */ }
      } else if (rule instanceof CSSMediaRule) {
        if (window.matchMedia(rule.conditionText).matches) visit(rule.cssRules);
      } else if ('cssRules' in rule) visit((rule as CSSGroupingRule).cssRules);
    }
  };
  for (const sheet of Array.from(document.styleSheets)) {
    try { visit(sheet.cssRules); } catch { /* cross-origin sheet */ }
  }
  return found;
}

// A border's width, style and colour only make sense together: a "solid" style with the width left at its default
// would draw a thick border. So when one of the three differs from the browser default, all three are written.
const LINE_GROUP = /^(border(?:-[a-z]+)*|outline|column-rule|row-rule)-(width|style|color)$/;

/**
 * When the stylesheet cannot be matched, rebuild the tracks from the layout: widen the grid a little and see which
 * tracks grow. Growing tracks become flexible (`fr`, in the same proportions); the rest keep their size.
 */
function measuredGrid(el: Element, prop: string): string {
  const html = el as HTMLElement;
  const read = () => getComputedStyle(el).getPropertyValue(prop).split(/\s+/).map((t) => parseFloat(t));
  const before = read();
  if (before.some((n) => Number.isNaN(n))) return '';
  const saved = html.style.width;
  const box = html.getBoundingClientRect();
  html.style.width = `${box.width + 40}px`;
  const after = read();
  html.style.width = saved;
  if (after.length !== before.length) return '';
  const grew = before.map((n, i) => Math.abs(after[i] - n) > 0.5);
  const flexible = before.reduce((sum, n, i) => (grew[i] ? sum + n : sum), 0);
  return before.map((n, i) => (grew[i] ? `minmax(0, ${(n / (flexible || 1)).toFixed(3)}fr)` : `${n}px`)).join(' ');
}

function styleText(
  style: CSSStyleDeclaration,
  defaults: Defaults,
  options: { keepSize: boolean; source?: Element; parent?: CSSStyleDeclaration | null },
): string {
  const entries: Array<[string, string]> = [];
  const changedGroups = new Set<string>();
  for (let i = 0; i < style.length; i += 1) {
    const name = style[i];
    if (SKIP_PROPS.has(name)) continue;
    if (!options.keepSize && SIZE_PROPS.has(name)) continue;
    let value = style.getPropertyValue(name);
    if (options.source && GRID_PROPS.includes(name) && value !== 'none') {
      value = authoredGrid(options.source, name) || (name === 'grid-template-columns' ? measuredGrid(options.source, name) : '');
      if (!value) continue; // implicit rows: let the layout size them again
    }
    const group = LINE_GROUP.exec(name)?.[1];
    if (group) {
      entries.push([name, value]);
      if (value !== defaults[name]) changedGroups.add(group);
      continue;
    }
    if (value === defaults[name]) continue;
    if (options.parent && INHERITED.has(name) && options.parent.getPropertyValue(name) === value) continue;
    entries.push([name, value]);
  }
  let css = '';
  for (const [name, value] of entries) {
    const group = LINE_GROUP.exec(name)?.[1];
    if (group && !changedGroups.has(group)) continue;
    css += `${name}:${value};`;
  }
  return css;
}

/** Decorative ::before / ::after content (chevrons, bars, dots) is not part of the DOM, so it becomes real elements. */
function pseudoElement(source: Element, which: '::before' | '::after', baseline: Baseline): Element | null {
  const style = getComputedStyle(source, which);
  const content = style.getPropertyValue('content');
  const quoted = /^"(.*)"$/s.exec(content || '');
  if (!quoted) return null;
  const node = document.createElement('span');
  node.textContent = quoted[1].replace(/\\"/g, '"');
  node.setAttribute('style', styleText(style, defaultsFor(node, baseline), { keepSize: true }));
  node.setAttribute('aria-hidden', 'true');
  return node;
}

function cloneStyled(source: Element, baseline: Baseline, parent: CSSStyleDeclaration | null): Element | null {
  if (source.matches(SKIP_SELECTOR)) return null;
  const copy = source.cloneNode(false) as Element;
  const computed = getComputedStyle(source);
  const css = styleText(computed, defaultsFor(source, baseline), {
    keepSize: source instanceof SVGElement,
    source,
    parent: FORM_CONTROLS.has(source.tagName) ? null : parent,
  });
  copy.removeAttribute('class');
  copy.removeAttribute('style');
  if (css) copy.setAttribute('style', css);
  for (const attr of Array.from(copy.attributes)) {
    if (/^(on|@|v-|data-v-)/.test(attr.name) || attr.name === 'tabindex' || attr.name === 'aria-controls') copy.removeAttribute(attr.name);
  }
  if (source.classList.contains('cq-chev')) copy.setAttribute('data-export-chev', '');
  if (copy.tagName === 'DETAILS') {
    if ((source as HTMLDetailsElement).open) copy.setAttribute('open', '');
    else copy.removeAttribute('open');
  }
  const before = pseudoElement(source, '::before', baseline);
  if (before) copy.appendChild(before);
  for (const child of Array.from(source.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) copy.appendChild(child.cloneNode());
    else if (child.nodeType === Node.ELEMENT_NODE) {
      const tag = (child as Element).tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE') continue;
      const nested = cloneStyled(child as Element, baseline, computed);
      if (nested) copy.appendChild(nested);
    }
  }
  const after = pseudoElement(source, '::after', baseline);
  if (after) copy.appendChild(after);
  return copy;
}

/**
 * Copies the on-screen elements with their styles and returns the HTML. Run it once per state of the page
 * (for example per open tab); the entrance animations are switched off for the duration so colours are final.
 */
export function captureHtml(elements: Element[]): string {
  const hush = document.createElement('style');
  hush.textContent = '*,*::before,*::after{animation:none!important;transition:none!important}';
  document.head.appendChild(hush);
  const baseline = openBaseline();
  try {
    return elements
      .map((el) => cloneStyled(el, baseline, null))
      .filter((node): node is Element => !!node)
      .map((node) => node.outerHTML)
      .join('\n');
  } finally {
    baseline.frame.remove();
    hush.remove();
  }
}

/** A calm solid page colour that suits the theme on screen; the app's own backdrop is a gradient that does not translate. */
function pageBackground(from: Element): string {
  const match = /rgba?\((\d+)[ ,]+(\d+)[ ,]+(\d+)/.exec(getComputedStyle(from).color);
  const light = match ? (0.2126 * +match[1] + 0.7152 * +match[2] + 0.0722 * +match[3]) > 140 : true;
  return light ? '#0a0e1c' : '#f3f5fa';
}

// Tabs (one copy of the tab row and one panel per section), filter chips and dropdown arrows.
const PAGE_SCRIPT = `(function(){
  function showSection(id){
    [].slice.call(document.querySelectorAll('[data-export-panel],[data-export-nav]')).forEach(function(n){
      var key=n.getAttribute('data-export-panel')||n.getAttribute('data-export-nav');
      n.style.display=key===id?'':'none';
    });
  }
  [].slice.call(document.querySelectorAll('[data-export-tab]')).forEach(function(tab){
    tab.style.cursor='pointer';
    tab.addEventListener('click',function(){showSection(tab.getAttribute('data-export-tab'));});
  });
  [].slice.call(document.querySelectorAll('details')).forEach(function(d){d.addEventListener('toggle',function(){
    var c=d.querySelector('[data-export-chev]');if(c)c.style.transform=d.open?'rotate(180deg)':'none';
  });});
  var chips=[].slice.call(document.querySelectorAll('[data-export-filter]'));
  if(!chips.length)return;
  function snap(el){var kids=[].slice.call(el.children).map(function(k){return k.getAttribute('style')||'';});return{self:el.getAttribute('style')||'',kids:kids};}
  function apply(el,st){el.setAttribute('style',st.self+'cursor:pointer;');[].slice.call(el.children).forEach(function(k,i){k.setAttribute('style',st.kids[i]||'');});}
  var onChip=chips.filter(function(c){return c.getAttribute('aria-pressed')==='true';})[0]||chips[0];
  var offChip=chips.filter(function(c){return c.getAttribute('aria-pressed')!=='true';})[0]||onChip;
  var on=snap(onChip),off=snap(offChip);
  var rows=[].slice.call(document.querySelectorAll('[data-export-tags]'));
  chips.forEach(function(chip){chip.style.cursor='pointer';chip.addEventListener('click',function(){
    var id=chip.getAttribute('data-export-filter');
    chips.forEach(function(c){var p=c===chip;c.setAttribute('aria-pressed',p?'true':'false');apply(c,p?on:off);});
    rows.forEach(function(r){var tags=(r.getAttribute('data-export-tags')||'').split(' ');r.style.display=(id==='all'||tags.indexOf(id)>-1)?'':'none';});
  });});
})();`;

const escapeHtml = (text: string) => text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c] as string));

export type DocumentOptions = { title: string; subtitle?: string; maxWidth?: string; theme: Element };

/** Wraps captured HTML into the standalone document. */
export function documentHtml(bodyHtml: string, options: DocumentOptions): string {
  const style = getComputedStyle(options.theme);
  const background = pageBackground(options.theme);
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(options.title)}</title>
<style>
html{background:${background};}
body{margin:0;padding:2rem 1rem;font-family:${style.fontFamily};color:${style.color};background:${background};-webkit-font-smoothing:antialiased;}
.report{max-width:${options.maxWidth ?? '72rem'};margin:0 auto;display:flex;flex-direction:column;gap:1rem;}
.report-meta{font-size:.8rem;opacity:.7;margin:0 0 .25rem;}
*{box-sizing:border-box;}
@media print{body{padding:0}}
</style>
</head>
<body>
<main class="report">
<p class="report-meta">${escapeHtml(options.subtitle ?? '')}</p>
${bodyHtml}
</main>
<script>${PAGE_SCRIPT}</script>
</body>
</html>
`;
}

/** Saves HTML as a file through the browser's download. */
export function downloadHtml(html: string, fileName: string): void {
  const url = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
