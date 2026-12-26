/** Runs the real compiled <script setup> of a view; makeRequest and the module list are replaced, Vue's reactivity is not. */
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { createContext, runInContext } from 'node:vm';
import { dirname, resolve } from 'node:path';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import { transformSync } from 'esbuild';
import { createSSRApp, h, nextTick, reactive, ref } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { moduleViews, type ModuleInfo } from '../src/utils/modules';

export type Request = { url: string; init?: RequestInit };
type Options = { modules?: ModuleInfo[] | null; props?: Record<string, unknown>; address?: string; respond?: (request: Request) => unknown; stubs?: Record<string, unknown>;
  /** For renderView: values its refs hold when it is drawn, by name. */
  state?: Record<string, unknown> };

function load(path: string, { modules = null, address = '/', respond = () => ({}), stubs = {} }: Options) {
  const filename = fileURLToPath(new URL(`../src/${path}`, import.meta.url));
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
  const requests: Request[] = [];
  const list = ref(modules);
  const page = new URL(address, 'http://web');
  const window = { location: page, history: { state: null, pushState: (_s: unknown, _t: string, url: URL) => { page.href = String(url); }, replaceState() {} },
    addEventListener() {}, removeEventListener() {} };
  // Read by the composables themselves, which run outside this context.
  (globalThis as any).window = window;
  const makeRequest = async (url: string, init?: RequestInit) => { requests.push({ url, init }); const body = await respond({ url, init });
    return body instanceof Response ? body : Response.json(body); };
  // The view and the app files it imports run in one context, so all of them get the same stand-ins.
  const context = createContext({
    URLSearchParams, URL, console, Date, Intl, setTimeout, clearTimeout, setInterval, clearInterval, Blob, AbortController, window, Response,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, document: { getElementById: () => null, addEventListener() {}, removeEventListener() {} },
  });
  const loaded = new Map<string, any>();
  const run = (file: string, source: string) => {
    const code = transformSync(source, { loader: 'ts', format: 'cjs', define: { 'import.meta.env': '{}' } }).code;
    const module = { exports: {} as any };
    loaded.set(file, module.exports);
    runInContext(`(function (module, exports, require) {${code}\n})`, context, { filename: file })(module, module.exports, (name: string) => {
      const stub = Object.keys(stubs).find((end) => name.endsWith(end));
      if (stub) return stubs[stub];
      if (name.endsWith('/ui/makeRequest')) return { makeRequest };
      if (name.endsWith('/composables/useModules')) return { useModules: () => ({ modules: list, load: async () => {}, ...moduleViews(list) }) };
      if (name.endsWith('/composables/useProjectScope')) return { useProjectScope: () => ({ projectId: ref('shop'), revision: ref('latest'), projects: ref([]), loaded: ref(true),
        loadError: ref(''), currentProject: ref(null), resolvedRevision: ref(null), refresh: async () => {}, load: async () => {}, select() {} }) };
      // Another component shows as its name and what it was given.
      if (name.endsWith('.vue')) return { __esModule: true, default: { render: () => h('stub', { name: name.split('/').at(-1)!.replace('.vue', '') }) } };
      if (!name.startsWith('.')) return createRequire(file)(name);
      const path = resolve(dirname(file), name.endsWith('.ts') ? name : `${name}.ts`);
      return loaded.get(path) ?? run(path, readFileSync(path, 'utf8'));
    });
    loaded.set(file, module.exports);
    return module.exports;
  };
  const script = compileScript(descriptor, { id: 'view-test' });
  const component = run(filename, script.content).default;
  const template = () => run(`${filename}.html`, compileTemplate({ id: 'view-test', filename, source: descriptor.template!.content,
    compilerOptions: { bindingMetadata: script.bindings, expressionPlugins: ['typescript'] } }).code).render;
  return { component, template, requests, list, page };
}

/** The state of a view after its setup, as if it were on screen. */
export function mountView(path: string, options: Options = {}) {
  const { component, requests, list, page } = load(path, options);
  const emitted: [string, unknown[]][] = [];
  const props = reactive({ ...options.props });
  const state = component.setup(props, { expose: () => {}, emit: (event: string, ...args: unknown[]) => emitted.push([event, args]) });
  const settle = async () => { for (let i = 0; i < 10; i++) { await new Promise((resolve) => setImmediate(resolve)); await nextTick(); } };
  return { state, props, requests, emitted, settle, list, page };
}

/** The HTML a view shows first, before anything it loads on opening. */
export async function renderView(path: string, options: Options = {}): Promise<string> {
  const { component, template } = load(path, options);
  const setup = (props: unknown, context: unknown) => {
    const state = component.setup(props, context);
    for (const [name, value] of Object.entries(options.state ?? {})) state[name].value = value;
    return state;
  };
  return renderToString(createSSRApp({ ...component, setup, render: template() }, options.props ?? {}));
}
