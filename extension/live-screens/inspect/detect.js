/* Runs in the page (world MAIN) while the component inspector is on. For one element it reads what the framework's
 * development build keeps about it and answers with hints: the components it was written in, innermost first. It knows
 * nothing about the project; match.js finds the hints in the UI map. The framework fields read here are not public API:
 * check them against real builds when a framework has a new major version (README, "Tested with"). */
(function (root) {
  'use strict';
  var MAX_HINTS = 60;

  function up(node) { return node.parentElement || (node.getRootNode && node.getRootNode().host) || null; }
  function keyOf(node, prefix) { for (var key in node) if (key.indexOf(prefix) === 0) return key; return null; }

  // --- Angular: window.ng exists in development builds only.
  function angularSelector(type) {
    var parts = type && type.ɵcmp && type.ɵcmp.selectors && type.ɵcmp.selectors[0];
    if (!parts || parts.some(function (part) { return typeof part !== 'string'; })) return undefined;   // classes and :not()
    var out = parts[0];
    for (var i = 1; i < parts.length; i += 2) out += '[' + parts[i] + (parts[i + 1] ? '="' + parts[i + 1] + '"' : '') + ']';
    return out;
  }
  function angular(element, env) {
    var hints = [], node = element, component;
    while (node && hints.length < MAX_HINTS && (component = env.ng.getOwningComponent(node))) {
      var type = component.constructor, info = type.ɵcmp && type.ɵcmp.debugInfo;
      hints.push({ name: (info && info.className) || type.name.replace(/^_+/, ''), file: info && info.filePath, selector: angularSelector(type), own: true });
      node = env.ng.getHostElement(component);
    }
    return hints;
  }

  // --- Vue 3: `ctx` is the component whose template holds the element, also for slot content; `parent` is where it is mounted.
  /** Before Vue 3.5 a static element has no `ctx`. It is slot content when it sits in a slot's fragment (key "_default"). */
  function inSlot(vnode, element, slotted) {
    if (!vnode || typeof vnode !== 'object') return null;
    if (vnode.el === element && typeof vnode.type === 'string') return slotted;
    var inside = slotted || (typeof vnode.type === 'symbol' && /^_/.test(String(vnode.key))), children = Array.isArray(vnode.children) ? vnode.children : [];
    for (var i = 0; i < children.length; i += 1) { var found = inSlot(children[i], element, inside); if (found !== null) return found; }
    return null;
  }
  /** The element's own vnode. After a parent renders again, Vue 3.5 links the root element of a child component to the child's
   * component vnode, whose `ctx` is the parent. The innermost component still has the element's own vnode as its root. */
  function vnodeOf(node) {
    var vnode = node.__vnode;
    if (!vnode || !vnode.type || typeof vnode.type === 'string') return vnode;
    var root = node.__vueParentComponent.subTree;
    return root && root.el === node && typeof root.type === 'string' ? root : null;
  }
  function vue(node) {
    var hints = [], seen = [], vnode = vnodeOf(node), instance = vnode && vnode.ctx;
    if (!instance) {
      instance = node.__vueParentComponent;
      if (inSlot(instance.subTree, node, false) && instance.vnode && instance.vnode.ctx) instance = instance.vnode.ctx;
    }
    while (instance && seen.indexOf(instance) < 0 && hints.length < MAX_HINTS) {
      seen.push(instance);
      hints.push({ name: instance.type.name || instance.type.__name, file: instance.type.__file, own: true });
      instance = (instance.vnode && instance.vnode.ctx) || instance.parent;
    }
    return hints;
  }

  // --- Svelte: `loc.file` is where the element is written; Svelte 5 also links the blocks and components around it.
  function svelte(node) {
    var hints = [{ file: node.__svelte_meta.loc.file, own: true }];
    for (var above = node.__svelte_meta.parent; above && hints.length < MAX_HINTS; above = above.parent) {
      if (above.file && above.file !== hints[hints.length - 1].file) hints.push({ file: above.file, own: true });
    }
    if (hints.length === 1) {                                           // Svelte 4 keeps no parents: read the elements above
      for (var element = up(node); element && hints.length < MAX_HINTS; element = up(element)) {
        var meta = element.__svelte_meta;
        if (meta && meta.loc && !hints.some(function (hint) { return hint.file === meta.loc.file; })) hints.push({ file: meta.loc.file, own: true });
      }
    }
    return hints;
  }

  // --- React: a fiber's owner is the component whose JSX created it; the file is where that JSX is written.
  function reactName(type) {
    if (!type) return undefined;
    if (typeof type === 'function') return type.displayName || type.name || undefined;
    return typeof type === 'object' ? type.displayName || reactName(type.type || type.render) : undefined;
  }
  /** React 19 keeps an Error made by the JSX call. Its frames are the JSX function, the component's code, then React's
   * bottom marker; a server component's frame is wrapped in about://React/Server/. A bundled chunk names no file. */
  function frameFile(stack) {
    var lines = String(stack || '').split('\n').slice(1);
    for (var i = 0; i < lines.length; i += 1) {
      if (/react_stack_bottom_frame|react-stack-bottom-frame/.test(lines[i])) return undefined;
      var match = /((?:https?|file|webpack-internal|about):\/\/\S+?):\d+(?::\d+)?\)?$/.exec(lines[i]);
      if (!match || /fakeJSXCallSite|jsx(-dev)?-runtime|jsx_runtime|jsx-dev/.test(lines[i])) continue;
      if (/\/_next\/static\/chunks\/|\/\.next\//.test(match[1])) return undefined;
      return match[1].replace(/^[a-z-]+:\/\/[^/]*/i, '').replace(/[?#].*$/, '').replace(/^.*\/\.\//, '/');
    }
    return undefined;
  }
  function reactFile(item) {
    if (item._debugSource) return item._debugSource.fileName;            // React 18 and older
    var error = item._debugStack || item.debugStack;                     // a fiber, or a server component's record
    return error ? frameFile(error.stack) : undefined;
  }
  function react(fiber) {
    var hints = [], current = fiber, owner = fiber._debugOwner;
    while (owner && hints.length < MAX_HINTS) {
      hints.push({ name: owner.type ? reactName(owner.type) : owner.name, file: reactFile(current) });
      current = owner;
      owner = owner._debugOwner || owner.owner;
    }
    return hints;
  }

  /** {framework, build: 'development'|'production'|null, hints}. The nearest framework above the element answers. */
  function detect(element, env) {
    var production = null;
    for (var node = element; node; node = up(node)) {
      if (node.__svelte_meta && node.__svelte_meta.loc) return { framework: 'svelte', build: 'development', hints: svelte(node) };
      if (node.__vueParentComponent) return { framework: 'vue', build: 'development', hints: vue(node) };
      var key = keyOf(node, '__reactFiber$');
      if (key && node[key]) {
        if ('_debugOwner' in node[key]) return { framework: 'react', build: 'development', hints: react(node[key]) };
        return { framework: 'react', build: 'production', hints: [] };
      }
      if (env.ng && env.ng.getOwningComponent) {
        var hints = angular(node, env);
        if (hints.length) return { framework: 'angular', build: 'development', hints: hints, overlay: Boolean(element.closest && element.closest('.cdk-overlay-container')) };
      } else if (node.hasAttribute && node.hasAttribute('ng-version')) production = production || 'angular';
      if (node.__vue_app__) production = production || 'vue';
    }
    if (!production && env.__svelte && !(env.ng && env.ng.getOwningComponent)) production = 'svelte';
    return { framework: production, build: production ? 'production' : null, hints: [] };
  }

  /** Every component with an element on the page now, innermost first per element: {name, file}, each once. */
  function present(env) {
    var seen = {}, out = [], all = env.document.querySelectorAll('body *'), step = Math.ceil(all.length / 3000) || 1;
    for (var i = 0; i < all.length && out.length < 400; i += step) {
      detect(all[i], env).hints.forEach(function (hint) {
        var key = hint.name + '|' + hint.file;
        if (!Object.prototype.hasOwnProperty.call(seen, key)) { seen[key] = true; out.push({ name: hint.name, file: hint.file }); }
      });
    }
    return out;
  }

  if (typeof module !== 'undefined' && module.exports) { module.exports = { detect: detect, present: present, frameFile: frameFile, angularSelector: angularSelector }; return; }
  if (!root || root.__indexrDetect) return;
  root.__indexrDetect = true;
  // The panel (isolated world) asks by an event on the element, and reads the answer before dispatchEvent returns.
  root.document.addEventListener('indexr-present', function () {
    var answer = [];
    try { answer = present(root); } catch (error) { /* the panel then lists every candidate */ }
    root.document.dispatchEvent(new CustomEvent('indexr-present-answer', { detail: JSON.stringify(answer) }));
  });
  root.addEventListener('indexr-inspect', function (event) {
    var answer;
    try { answer = detect(event.composedPath()[0], root); } catch (error) { answer = { framework: null, build: null, hints: [], error: String(error).slice(0, 200) }; }
    event.stopImmediatePropagation();
    root.document.dispatchEvent(new CustomEvent('indexr-inspect-answer', { detail: JSON.stringify(answer) }));
  }, true);
})(typeof window !== 'undefined' ? window : undefined);
