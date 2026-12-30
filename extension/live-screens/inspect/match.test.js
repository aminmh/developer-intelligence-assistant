const test = require('node:test');
const assert = require('node:assert/strict');
const { match, detail, impact, appOf, handlers, usage, cleanHints } = require('./match.js');

const component = (file, name, extra = {}) => ({ id: `${file}#${name}`, file, name, line: 1, uses: [], stores: [], http_calls: [], via_imports: [], ...extra });
const map = {
  components: [
    component('src/App.tsx', 'App', { uses: ['src/pages/Orders.tsx#Orders'] }),
    component('src/pages/Orders.tsx', 'Orders', { uses: ['src/orders/Row.tsx#Row', 'src/ui/Button.tsx#Button'], stores: ['src/store.ts#cart'], http_calls: [1], via_imports: [0, 1] }),
    component('src/orders/Row.tsx', 'Row', { uses: ['src/orders/Badge.tsx#Badge'] }),
    component('src/orders/Badge.tsx', 'Badge'), component('src/users/Badge.tsx', 'Badge'),
    component('src/ui/Button.tsx', 'Button'),
    component('src/app/list.component.ts', 'ListComponent', { selector: 'li[orderRow]' }),
  ],
  routes: [{ path: '/orders', component_id: 'src/pages/Orders.tsx#Orders' }],
  stores: [{ id: 'src/store.ts#cart', name: 'cart', kind: 'zustand', file: 'src/store.ts', line: 3 }],
  http_calls: [{ id: 0, method: 'GET', url: '/api/me', raw: '', file: 'src/api.ts', line: 4 }, { id: 1, method: 'POST', url: null, raw: '`${base}/orders`', file: 'src/pages/Orders.tsx', line: 9 }],
};
const first = (hints) => { const found = match(hints, map); return found.chain[found.picked]; };

test('a file from the page finds the component, whatever folder or system it was built in', () => {
  for (const file of ['/home/me/shop/src/orders/Badge.tsx', '/src/orders/Badge.tsx', 'src/orders/Badge.tsx', 'C:\\work\\shop\\src\\orders\\Badge.tsx']) {
    assert.deepEqual(first([{ name: 'Badge', file }]), { state: 'mapped', id: 'src/orders/Badge.tsx#Badge', how: 'file', name: 'Badge' });
  }
});

test('without a file, the component around it tells two of the same name apart', () => {
  const inside = first([{ name: 'Badge' }, { name: 'Row' }, { name: 'Orders' }]);
  assert.deepEqual([inside.id, inside.how], ['src/orders/Badge.tsx#Badge', 'uses']);
  const alone = first([{ name: 'Badge' }]);
  assert.equal(alone.state, 'ambiguous');
  assert.equal(alone.ids.length, 2);
  assert.equal(first([{ name: 'Button' }]).how, 'name');                       // said to be by name only
});

test("a library's component is skipped, even when the project has one of that name", () => {
  const found = match([{ name: 'Button', file: '/shop/node_modules/.vite/deps/ui.js' }, { name: 'Orders', file: '/src/pages/Orders.tsx' }], map);
  assert.deepEqual([found.picked, found.chain[0].state, found.chain[1].id], [1, 'outside', 'src/pages/Orders.tsx#Orders']);
});

test('a project file the map does not list is reported, not replaced by its parent', () => {
  const entry = first([{ name: 'NewThing', file: '/src/orders/NewThing.tsx' }, { name: 'Orders', file: '/src/pages/Orders.tsx' }]);
  assert.deepEqual(entry, { state: 'unindexed', name: 'NewThing', file: '/src/orders/NewThing.tsx' });
  // A Vue or Svelte file is the component itself: another component of the same name is not a match.
  assert.equal(first([{ name: 'Button', file: '/src/new/Button.vue', own: true }]).state, 'unindexed');
  // In React the file is where the JSX is written, so a helper file still leads to its component by name.
  assert.equal(first([{ name: 'Orders', file: '/src/pages/renderCell.tsx' }]).id, 'src/pages/Orders.tsx#Orders');
});

test('an Angular class is found by its selector when the build gives no file', () => {
  assert.equal(first([{ name: 'ListComponent2', selector: 'li[orderRow]', own: true }]).how, 'selector');
  assert.equal(first([{ name: 'ListComponent2', own: true }]).id, 'src/app/list.component.ts#ListComponent');
});

test('hints are bounded and typed, since a page can send anything', () => {
  assert.deepEqual(cleanHints('x'), []);
  assert.deepEqual(cleanHints([null, 3, { name: {} }]), []);
  assert.equal(cleanHints(Array(500).fill({ name: 'A' })).length, 60);
  assert.equal(cleanHints([{ name: 'x'.repeat(5000) }])[0].name.length, 200);
  assert.deepEqual(match([], map), { chain: [], picked: -1 });
});

const chain = (length, extra = {}) => Array.from({ length }, (_, index) => component(`src/C${index}.tsx`, `C${index}`, { uses: index ? [`src/C${index - 1}.tsx#C${index - 1}`] : [], ...extra }));
const names = (items) => items.map((item) => item.name);

test('a change reaches the screens of every component around it, however deep, its own route first', () => {
  const deep = { components: chain(12), routes: [{ path: '/far', component_id: 'src/C11.tsx#C11' }, { path: '/own', component_id: 'src/C0.tsx#C0' }, { path: '/other', component_id: null }] };
  const found = impact(deep, 'src/C0.tsx#C0');
  assert.deepEqual([found.screens, found.containers, found.opened], [['/own', '/far'], 11, []]);
  const loop = { components: [component('a.tsx', 'A', { uses: ['b.tsx#B'] }), component('b.tsx', 'B', { uses: ['a.tsx#A'] })], routes: [] };
  assert.equal(impact(loop, 'a.tsx#A').containers, 1);                          // components that contain each other end
});

test('what the map cannot follow to a screen is named, so a short list does not look complete', () => {
  const shared = { routes: [{ path: '/orders', component_id: 'p.ts#Page' }], components: [component('i.ts', 'Input'), component('p.ts', 'Page', { uses: ['i.ts#Input'] }),
    component('d.ts', 'Dialog', { uses: ['i.ts#Input'] }), component('o.ts', 'Old', { uses: ['i.ts#Input'], unused: true }), component('s.ts', 'Shell', { uses: ['i.ts#Input'], layout: true })] };
  const input = impact(shared, 'i.ts#Input');
  assert.deepEqual([input.screens, names(input.opened), names(input.layouts)], [['/orders'], ['Dialog'], ['Shell']]);   // the unused one is neither
  assert.deepEqual(names(impact(shared, 'd.ts#Dialog').opened), ['Dialog']);
  assert.equal(impact(shared, 'o.ts#Old').unused, true);
  shared.components.push(component('app.ts', 'App', { uses: ['p.ts#Page'] }));                                       // the root is around the screens, not a dialog
  assert.deepEqual([names(impact(shared, 'p.ts#Page').opened), names(impact(shared, 'p.ts#Page').layouts)], [[], ['App']]);
  shared.components.pop();
  shared.components[4].layout_of = ['/a', '/b'];
  assert.deepEqual([impact(shared, 'i.ts#Input').screens, impact(shared, 'i.ts#Input').layouts], [['/orders', '/a', '/b'], []]);
});

test('a monorepo mapped as one project says that screens of several applications are mixed', () => {
  const root = (app) => component(`apps/${app}/app.ts`, 'AppComponent', { selector: 'app-root', layout: true, layout_of: ['/a', '/b'], uses: app === 'tenant' ? ['bar.ts#Bar'] : [] });
  const two = { routes: [{ path: '/a', component_id: 'a.ts#A' }], components: [root('tenant'), root('client'), component('bar.ts', 'Bar'), component('a.ts', 'A')] };
  assert.deepEqual([impact(two, 'bar.ts#Bar').mixed, impact(two, 'a.ts#A').mixed], [2, 0]);                // A is reached by its own route only
  two.components.splice(1, 1);
  assert.equal(impact(two, 'bar.ts#Bar').mixed, 0);
});

test('details are the ones the UI map shows', () => {
  const orders = detail(map, 'src/pages/Orders.tsx#Orders');
  assert.deepEqual(orders.routes, ['/orders']);
  assert.deepEqual(orders.uses.map((item) => item.name), ['Row', 'Button']);
  assert.deepEqual(orders.used_by.map((item) => item.name), ['App']);
  assert.equal(orders.stores[0].at, 'src/store.ts:3');
  assert.deepEqual(orders.requests.map((call) => [call.method, call.url, call.direct, call.dynamic]), [['POST', '`${base}/orders`', true, true], ['GET', '/api/me', false, false]]);
  assert.equal(detail(map, 'nope'), null);
});

test('in a workspace, the page\'s application is the one that alone contains a component around the element', () => {
  const both = ['apps/client', 'apps/tenant'];
  const workspace = { workspace_apps: [{ root: 'apps/client', name: 'client' }, { root: 'apps/tenant', name: 'tenant' }], app: 'apps/tenant', routes: [],
    components: [component('apps/client/app.ts', 'AppComponent', { selector: 'app-root', layout: true, layout_of: ['/a'], apps: ['apps/client'] }),
      component('apps/tenant/app.ts', 'AppComponent', { selector: 'app-root', layout: true, layout_of: ['/b'], apps: ['apps/tenant'], uses: ['libs/bar.ts#Bar'] }), component('libs/bar.ts', 'Bar', { apps: both })] };
  const bar = { name: 'Bar', file: '/w/libs/bar.ts', own: true };
  assert.equal(appOf([bar, { name: 'AppComponent', file: '/w/apps/tenant/app.ts', own: true }], workspace), 'apps/tenant');
  assert.equal(appOf([bar], workspace), null);                                 // a shared component alone does not tell
  assert.equal(appOf([], workspace), null);
  assert.deepEqual([impact(workspace, 'libs/bar.ts#Bar').mixed, detail(workspace, 'libs/bar.ts#Bar').other_apps], [0, ['client']]);
  assert.deepEqual(detail(map, 'src/ui/Button.tsx#Button').other_apps, []);
});

test('the code that answers each request is kept in the order the requests are shown', () => {
  const page = { components: [component('p.ts', 'Page', { http_calls: [0, 1], via_imports: [2] })], routes: [], stores: [],
    http_calls: [{ id: 0, method: 'GET', url: '/a', file: 'p.ts', line: 1 }, { id: 1, method: 'GET', url: null, raw: 'x', file: 'p.ts', line: 2 }, { id: 2, method: 'POST', url: '/b', file: 'api.ts', line: 3 }] };
  const api = { project_id: 'api', available: true, handlers: { 'GET /a': [{ handler: 'A@index', route: 'GET /api/a', file: 'app/A.php', line: 7 }] } };
  const found = handlers(page, 'p.ts#Page', { back_ends: [api, { project_id: 'old', available: false, reason: 'Not indexed.' }], hidden: 0 });
  assert.deepEqual(found.requests, [[{ back_end: 'api', route: 'GET /api/a', handler: 'A@index', file: 'app/A.php', line: 7, possible: false }], null, []]);   // unknown address, then no route
  assert.deepEqual([found.state, found.reasons], ['ready', ['old: Not indexed.']]);
  // When they were last used: only the routes this component's requests lead to.
  const used = usage({ back_ends: [{ project_id: 'api', available: true, since: 5, window_hours: 168, routes: { 'GET /api/a': { requests: 3, last: 9 }, 'GET /api/pay': { requests: 1, last: 1 } } }, { project_id: 'x', available: false, reason: 'Off.' }] }, found.requests);
  assert.deepEqual(used.api, { available: true, reason: null, since: 5, hours: 168, routes: { 'GET /api/a': { requests: 3, last: 9 } } });
  assert.deepEqual([used.x.available, used.x.reason, used.x.routes, usage(null, [])], [false, 'Off.', {}, {}]);
  const state = (answer) => handlers(page, 'p.ts#Page', answer).state;
  assert.deepEqual([state({ back_ends: [] }), state({ back_ends: [], hidden: 1 }), state({ back_ends: [{ available: false }] }), state(null)], ['none', 'hidden', 'unavailable', 'none']);
});
