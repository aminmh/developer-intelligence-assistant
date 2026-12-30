const test = require('node:test');
const assert = require('node:assert/strict');
const { detect, present, frameFile, angularSelector } = require('./detect.js');

const element = (fields = {}, parentElement = null) => ({ parentElement, getRootNode: () => ({}), hasAttribute: () => false, ...fields });
const fiberKey = '__reactFiber$abc';

test('React 19: the file is the first frame past the JSX runtime, in Chrome and Firefox', () => {
  const chrome = 'Error: react-stack-top-frame\n    at exports.jsxDEV (http://localhost:5173/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1:247:30)\n    at Orders (http://localhost:5173/src/pages/Orders.tsx?t=17:12:5)';
  const firefox = 'react-stack-top-frame\nexports.jsxDEV@http://localhost:5173/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1:247:30\nOrders@http://localhost:5173/src/pages/Orders.tsx:12:5';
  assert.equal(frameFile(chrome), '/src/pages/Orders.tsx');
  assert.equal(frameFile(firefox), '/src/pages/Orders.tsx');
  assert.equal(frameFile('Error\n    at X (webpack-internal:///(app-pages-browser)/./components/Row.tsx:9:1)'), '/components/Row.tsx');
  const server = 'Error: react-stack-top-frame\n    at fakeJSXCallSite (webpack-internal:///(app-pages-browser)/./node_modules/next/dist/compiled/react-server-dom-webpack/client.js:3692:19)\n    at Card (about://React/Server/webpack-internal:///(rsc)/./components/Card.tsx?9:11:88)\n    at Object.react_stack_bottom_frame (webpack-internal:///x.js:1:1)';
  assert.equal(frameFile(server), '/components/Card.tsx');
  assert.equal(frameFile(server.replace(/webpack-internal:\/\/\/\(rsc\).*?tsx/, 'file:///app/.next/dev/server/chunks/a.js')), undefined);
  assert.equal(frameFile(server.split('\n').filter((line) => !line.includes('Card')).join('\n')), undefined);        // never a frame of React itself
  assert.equal(frameFile('Error\n    at X (http://localhost:3000/_next/static/chunks/_0m.js:9:1)'), undefined);     // a chunk is not a source file
  assert.equal(frameFile(undefined), undefined);
});

test('React: owners are the components that wrote the element, through memo and server components', () => {
  function Row() {} function Page() {}
  const page = { type: Page, _debugOwner: null, _debugSource: { fileName: '/s/App.tsx' } };
  const row = { type: { type: Row }, _debugOwner: page, _debugSource: { fileName: '/s/Page.tsx' } };
  const found = detect(element({ [fiberKey]: { _debugOwner: row, _debugSource: { fileName: '/s/Row.tsx' } } }), {});
  assert.deepEqual(found, { framework: 'react', build: 'development', hints: [{ name: 'Row', file: '/s/Row.tsx' }, { name: 'Page', file: '/s/Page.tsx' }] });
  const server = detect(element({ [fiberKey]: { _debugOwner: { name: 'Card', env: 'Server', owner: { name: 'OrdersPage', owner: null } } } }), {});
  assert.deepEqual(server.hints.map((hint) => hint.name), ['Card', 'OrdersPage']);
});

test('production builds are recognised, not guessed at', () => {
  assert.deepEqual(detect(element({ [fiberKey]: { return: {} } }), {}), { framework: 'react', build: 'production', hints: [] });
  assert.equal(detect(element({ __vue_app__: {} }), {}).framework, 'vue');
  assert.equal(detect(element({ hasAttribute: (name) => name === 'ng-version' }), {}).framework, 'angular');
  assert.equal(detect(element(), { __svelte: { v: new Set(['5']) } }).framework, 'svelte');
  assert.deepEqual(detect(element(), {}), { framework: null, build: null, hints: [] });
});

test('Vue: slot content belongs to the component whose template holds it', () => {
  const page = { type: { __name: 'Page', __file: '/s/Page.vue' }, vnode: {}, parent: null };
  const card = { type: { __name: 'Card', __file: '/s/Card.vue' }, vnode: { ctx: page }, parent: page };
  const slotted = detect(element({ __vnode: { ctx: page }, __vueParentComponent: card }), {});
  assert.deepEqual(slotted.hints.map((hint) => hint.name), ['Page']);
  // Before 3.5 a static element has no ctx: its place in the tree tells whether it is Card's own or in Card's slot.
  const inSlot = {}, own = {};
  const older = { type: { __name: 'Card', __file: '/s/Card.vue' }, vnode: { ctx: page }, parent: page, subTree: { type: 'section', key: null, children: [
    { type: 'h2', el: own, children: 'Title' }, { type: Symbol('Fragment'), key: '_default', children: [{ type: 'p', el: inSlot, children: 'x' }] }] } };
  assert.equal(detect(Object.assign(inSlot, element({ __vnode: { ctx: null }, __vueParentComponent: older })), {}).hints[0].name, 'Page');
  assert.equal(detect(Object.assign(own, element({ __vnode: { ctx: null }, __vueParentComponent: older })), {}).hints[0].name, 'Card');
  assert.deepEqual(detect(element({ __vnode: { ctx: card }, __vueParentComponent: card }), {}).hints.map((hint) => hint.name), ['Card', 'Page']);
});

test('Vue 3.5: a root element is still its own component\'s after the parent rendered again', () => {
  const page = { type: { __name: 'Page' }, vnode: {}, parent: null };
  const button = { type: { __name: 'BaseButton' }, vnode: { ctx: page }, parent: page };
  const names = (node) => detect(node, {}).hints.map((hint) => hint.name);
  // Vue then links the element to the vnode of BaseButton, which Page wrote, and no longer to the one of <button>.
  const own = element({ __vnode: { type: button.type, ctx: page }, __vueParentComponent: button });
  button.subTree = { type: 'button', el: own, ctx: button };
  assert.deepEqual(names(own), ['BaseButton', 'Page']);
  // The root of a component without a template of its own, such as Transition, is what Page put into it.
  const transition = { type: { name: 'BaseTransition' }, vnode: { ctx: page }, parent: page };
  const passed = element({ __vnode: { type: () => null, ctx: page }, __vueParentComponent: transition });
  transition.subTree = { type: 'div', el: passed, ctx: page };
  assert.deepEqual(names(passed), ['Page']);
  // A root that is no element, such as Suspense: the component it is mounted in.
  const waiting = element({ __vnode: { type: button.type, ctx: page }, __vueParentComponent: { ...button, subTree: { type: {}, ctx: button } } });
  assert.deepEqual(names(waiting), ['BaseButton', 'Page']);
});

test('Angular: attribute selectors are written as the UI map writes them', () => {
  assert.equal(angularSelector({ ɵcmp: { selectors: [['li', 'orderRow', '']] } }), 'li[orderRow]');
  assert.equal(angularSelector({ ɵcmp: { selectors: [['order-badge']] } }), 'order-badge');
  assert.equal(angularSelector({ ɵcmp: { selectors: [['', 8, 'x']] } }), undefined);
});

test('an element inside a shadow root is followed to its host', () => {
  const hostElement = element({ __svelte_meta: { loc: { file: 'src/Card.svelte' } } });
  assert.deepEqual(detect(element({ getRootNode: () => ({ host: hostElement }) }), {}).hints, [{ file: 'src/Card.svelte', own: true }]);
});

test('the components on the page are listed once each', () => {
  function Row() {} function Page() {}
  const fiber = { _debugOwner: { type: Row, _debugOwner: { type: Page, _debugOwner: null } } };
  const env = { document: { querySelectorAll: () => [element({ [fiberKey]: fiber }), element({ [fiberKey]: fiber }), element()] } };
  assert.deepEqual(present(env).map((item) => item.name), ['Row', 'Page']);
});
