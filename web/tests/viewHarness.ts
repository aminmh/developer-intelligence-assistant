/** Runs the real compiled <script setup> of a view; makeRequest and the module list are replaced, Vue's reactivity is not. */
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { runInNewContext } from 'node:vm';
import { compileScript, parse } from '@vue/compiler-sfc';
import { transformSync } from 'esbuild';
import { nextTick, reactive, ref } from 'vue';
import { moduleViews, type ModuleInfo } from '../src/utils/modules';

export type Request = { url: string; init?: RequestInit };
type Options = { modules?: ModuleInfo[] | null; props?: Record<string, unknown>; address?: string; respond?: (request: Request) => unknown; stubs?: Record<string, unknown> };

export function mountView(path: string, { modules = null, props = {}, address = '/', respond = () => ({}), stubs = {} }: Options = {}) {
  const filename = fileURLToPath(new URL(`../src/${path}`, import.meta.url));
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
  const code = transformSync(compileScript(descriptor, { id: 'view-test' }).content, { loader: 'ts', format: 'cjs' }).code;
  const componentRequire = createRequire(filename);
  const requests: Request[] = [];
  const emitted: [string, unknown[]][] = [];
  const list = ref(modules);
  const page = new URL(address, 'http://web');
  const window = { location: page, history: { state: null, pushState: (_s: unknown, _t: string, url: URL) => { page.href = String(url); }, replaceState() {} },
    addEventListener() {}, removeEventListener() {} };
  // Read by the composables themselves, which run outside this context.
  (globalThis as any).window = window;
  const makeRequest = async (url: string, init?: RequestInit) => { requests.push({ url, init }); const body = await respond({ url, init });
    return body instanceof Response ? body : Response.json(body); };
  const module = { exports: {} as any };
  runInNewContext(code, {
    module, exports: module.exports, URLSearchParams, URL, console, Date, Intl, setTimeout, clearTimeout, setInterval, clearInterval, Blob, AbortController, window,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, document: { getElementById: () => null, addEventListener() {}, removeEventListener() {} },
    require: (name: string) => {
      const stub = Object.keys(stubs).find((end) => name.endsWith(end));
      if (stub) return stubs[stub];
      if (name.endsWith('/ui/makeRequest')) return { makeRequest };
      if (name.endsWith('/composables/useModules')) return { useModules: () => ({ modules: list, load: async () => {}, ...moduleViews(list) }) };
      if (name.endsWith('/composables/useProjectScope')) return { useProjectScope: () => ({ projectId: ref('shop'), revision: ref('latest'), projects: ref([]), loaded: ref(true),
        loadError: ref(''), currentProject: ref(null), refresh: async () => {}, load: async () => {}, select() {} }) };
      if (name.endsWith('.vue')) return { default: {} };
      return componentRequire(name);
    },
  });
  const reactiveProps = reactive({ ...props });
  const state = module.exports.default.setup(reactiveProps, { expose: () => {}, emit: (event: string, ...args: unknown[]) => emitted.push([event, args]) });
  const settle = async () => { for (let i = 0; i < 10; i++) { await new Promise((resolve) => setImmediate(resolve)); await nextTick(); } };
  return { state, props: reactiveProps, requests, emitted, settle, list, page };
}
