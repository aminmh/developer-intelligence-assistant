// Chunks, code-metrics-1 (profile typescript-1) and call/input sites from one TypeScript program.
// Spec: .archcore/code-quality/language-fact-producers.spec.md, rules 7, 9, 22-27.
//
// Profile typescript-1:
// - units: classes (declarations and class expressions bound to a const); methods are methods,
//   constructors, accessors and arrow-function properties of a class body. Functions are top-level
//   function declarations and const-bound arrow or function expressions.
// - cyclomatic: 1 + if, for, for-in, for-of, while, do, non-default case, catch, ?:, &&, ||, ??
//   (and &&=, ||=, ??=). Callbacks inside a method count toward it; nested classes do not.
// - max_nesting: if (an else-if stays at its if's depth), for, for-in, for-of, while, do, switch, try.
// - type_checks: instanceof expressions and typeof comparisons.
// - reads_properties / writes_properties: this.<name> and this.#<name>; a compound assignment is a write.
// - instantiates / throws: `new X` and `throw new X`, resolved through the type checker to the
//   declaring symbol: a project declaration's symbol name, `<module>.<export>` for an import from a
//   package, or the global's name (Date, Error).
// - param_count: parameters without a `this` parameter.
// - constructor_dependencies: constructor parameters with a type annotation, resolved the same way.
// - resolved_types: supplied; the checker resolves types across files.
import crypto from "node:crypto";
import path from "node:path";
import ts from "typescript";
import { namesProjectFile } from "./inventory.mjs";

export const METRIC_SCHEMA = "code-metrics-1";
const MAX_CODE_CHARS = 3000;
const MAX_CALLS = 64;
const MAX_SITES_PER_FILE = 3000;
const MAX_EXAMPLES = 100;

const LANGUAGE = { ".ts": "typescript", ".tsx": "typescript", ".js": "javascript", ".jsx": "javascript",
  ".mjs": "javascript", ".cjs": "javascript", ".vue": "vue" };

export function languageOf(relative) {
  return LANGUAGE[path.extname(relative).toLowerCase()] || "javascript";
}

/** Same module name as projects/js_ts_index.py `_module_name`, so symbols agree across producers. */
export function moduleName(relative) {
  const dot = relative.lastIndexOf(".");
  const stem = dot > 0 ? relative.slice(0, dot) : relative;
  const readable = stem.replace(/[^A-Za-z0-9_]/g, "_").slice(0, 48).replace(/^_+|_+$/g, "") || "source";
  const digest = crypto.createHash("sha256").update(relative, "utf8").digest("hex").slice(0, 10);
  return `js_${readable}_${digest}`;
}

const sha256 = (text) => crypto.createHash("sha256").update(text.replace(/\r\n/g, "\n"), "utf8").digest("hex");
const isFunctionLike = (node) => node && (ts.isArrowFunction(node) || ts.isFunctionExpression(node));
const NESTING = new Set([ts.SyntaxKind.ForStatement, ts.SyntaxKind.ForInStatement, ts.SyntaxKind.ForOfStatement,
  ts.SyntaxKind.WhileStatement, ts.SyntaxKind.DoStatement, ts.SyntaxKind.SwitchStatement, ts.SyntaxKind.TryStatement]);
const BRANCHES = new Set([ts.SyntaxKind.IfStatement, ts.SyntaxKind.ForStatement, ts.SyntaxKind.ForInStatement,
  ts.SyntaxKind.ForOfStatement, ts.SyntaxKind.WhileStatement, ts.SyntaxKind.DoStatement,
  ts.SyntaxKind.CatchClause, ts.SyntaxKind.ConditionalExpression]);
const LOGICAL = new Set([ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken,
  ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.AmpersandAmpersandEqualsToken,
  ts.SyntaxKind.BarBarEqualsToken, ts.SyntaxKind.QuestionQuestionEqualsToken]);
const EQUALITY = new Set([ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken]);
const MODIFIERS = { [ts.SyntaxKind.AbstractKeyword]: "abstract", [ts.SyntaxKind.StaticKeyword]: "static",
  [ts.SyntaxKind.AsyncKeyword]: "async", [ts.SyntaxKind.PrivateKeyword]: "private",
  [ts.SyntaxKind.ProtectedKeyword]: "protected", [ts.SyntaxKind.PublicKeyword]: "public",
  [ts.SyntaxKind.ReadonlyKeyword]: "readonly", [ts.SyntaxKind.ExportKeyword]: "export",
  [ts.SyntaxKind.DefaultKeyword]: "default" };

function isAssignment(kind) {
  return kind >= ts.SyntaxKind.FirstAssignment && kind <= ts.SyntaxKind.LastAssignment;
}

/** Walk a body without entering nested class declarations or class expressions. */
function walk(node, visit) {
  ts.forEachChild(node, function inner(child) {
    if (ts.isClassDeclaration(child) || ts.isClassExpression(child)) return;
    visit(child);
    ts.forEachChild(child, inner);
  });
}

export class Extractor {
  constructor(program, files, realPath, { resolutions = new Map(), optionsFor = () => ({}) } = {}) {
    this.program = program;
    this.checker = program.getTypeChecker();
    this.files = files;            // [{ relative, fileName }]
    this.realPath = realPath;      // virtual file name -> relative path of the real file
    this.declarations = new Map(); // declaration node -> fq symbol name
    this.unsupported = [];
    this.unsupportedCount = 0;
    this.unresolvedImports = [];
    this.unresolvedImportCount = 0;
    this.resolutions = resolutions; // virtual file name -> module -> resolved virtual file name or null
    this.optionsFor = optionsFor;   // virtual file name -> compiler options of its imports
    this.localImportCount = 0;
    this.localImportsByLanguage = {};
    this.unresolvedLocalImports = [];
    this.unresolvedLocalImportCount = 0;
  }

  note(list, countKey, item) {
    this[countKey] += 1;
    if (list.length < MAX_EXAMPLES) list.push(item);
  }

  line(sourceFile, position) {
    return sourceFile.getLineAndCharacterOfPosition(position).line + 1;
  }

  // -- declarations ---------------------------------------------------------------------------

  /** Top-level functions, classes and their members of one file, as [{ kind, node, name, cls }]. */
  units(sourceFile, relative) {
    const found = [];
    const classMembers = (classNode, className) => {
      found.push({ kind: "class", node: classNode, name: className, cls: className });
      for (const member of classNode.members) {
        let name = null;
        if (ts.isConstructorDeclaration(member)) name = "constructor";
        else if ((ts.isMethodDeclaration(member) || ts.isGetAccessor(member) || ts.isSetAccessor(member)) && member.body)
          name = this.memberName(member, sourceFile, relative);
        else if (ts.isPropertyDeclaration(member) && isFunctionLike(member.initializer))
          name = this.memberName(member, sourceFile, relative);
        if (name) found.push({ kind: "method", node: member, name, cls: className });
      }
    };
    for (const statement of sourceFile.statements) {
      if (ts.isFunctionDeclaration(statement) && statement.body) {
        if (statement.name) found.push({ kind: "function", node: statement, name: statement.name.text, cls: null });
        else this.note(this.unsupported, "unsupportedCount", { file: relative,
          line: this.line(sourceFile, statement.getStart()), construct: "anonymous_function" });
      } else if (ts.isClassDeclaration(statement)) {
        if (statement.name) classMembers(statement, statement.name.text);
        else this.note(this.unsupported, "unsupportedCount", { file: relative,
          line: this.line(sourceFile, statement.getStart()), construct: "anonymous_class" });
      } else if (ts.isVariableStatement(statement)) {
        for (const declaration of statement.declarationList.declarations) {
          if (!ts.isIdentifier(declaration.name)) continue;
          if (isFunctionLike(declaration.initializer))
            found.push({ kind: "function", node: declaration, name: declaration.name.text, cls: null });
          else if (declaration.initializer && ts.isClassExpression(declaration.initializer))
            classMembers(declaration.initializer, declaration.name.text);
        }
      } else if (ts.isModuleDeclaration(statement)) {
        this.note(this.unsupported, "unsupportedCount", { file: relative,
          line: this.line(sourceFile, statement.getStart()), construct: "namespace" });
      }
    }
    return found;
  }

  memberName(member, sourceFile, relative) {
    const name = member.name;
    if (ts.isIdentifier(name) || ts.isPrivateIdentifier(name) || ts.isStringLiteral(name) || ts.isNumericLiteral(name))
      return name.text;
    this.note(this.unsupported, "unsupportedCount", { file: relative,
      line: this.line(sourceFile, member.getStart()), construct: "computed_member_name" });
    return null;
  }

  /** First pass: the symbol name of every declaration, so calls resolve across files. */
  index() {
    this.byFile = new Map();
    for (const { relative, fileName } of this.files) {
      const sourceFile = this.program.getSourceFile(fileName);
      if (!sourceFile) continue;
      const module = moduleName(relative);
      const units = this.units(sourceFile, relative);
      for (const statement of sourceFile.statements) {
        // Interfaces, type aliases and enums are not units, but references to them resolve to their names.
        if ((ts.isInterfaceDeclaration(statement) || ts.isTypeAliasDeclaration(statement) || ts.isEnumDeclaration(statement))
            && statement.name) this.declarations.set(statement, `${module}\\${statement.name.text}`);
      }
      for (const unit of units) {
        unit.fq = unit.kind === "method" ? `${module}\\${unit.cls}::${unit.name}` : `${module}\\${unit.name}`;
        this.declarations.set(unit.node, unit.fq);
        if (unit.kind === "class" && ts.isClassExpression(unit.node)) this.declarations.set(unit.node.parent, unit.fq);
      }
      this.byFile.set(relative, { sourceFile, module, units });
    }
  }

  // -- symbol resolution ----------------------------------------------------------------------

  /** `{ project: fq }`, `{ external: "<module>.<name>" }`, `{ global: name }` or null. */
  resolve(expression) {
    const target = ts.isPropertyAccessExpression(expression) ? expression.name : expression;
    let symbol = this.checker.getSymbolAtLocation(target);
    if (!symbol) {
      // `ns.X` where ns is `import * as ns from "pkg"`: the package is not resolved (rule 11).
      if (ts.isPropertyAccessExpression(expression) && ts.isIdentifier(expression.expression)) {
        const left = this.checker.getSymbolAtLocation(expression.expression);
        const spec = left && this.importSpecifier(left);
        if (spec) return { external: `${spec.module}.${expression.name.text}` };
      }
      return null;
    }
    const imported = this.importSpecifier(symbol);
    if (symbol.flags & ts.SymbolFlags.Alias) {
      try {
        const aliased = this.checker.getAliasedSymbol(symbol);
        if (aliased && aliased.declarations?.length && !(aliased.flags & ts.SymbolFlags.Alias)) symbol = aliased;
      } catch { /* an unresolved alias keeps the import */ }
    }
    for (const declaration of symbol.declarations || []) {
      const fq = this.declarations.get(declaration);
      if (fq) return { project: fq };
    }
    if (imported && imported.unresolved) {
      return { external: imported.name ? `${imported.module}.${imported.name}` : imported.module };
    }
    const declaration = (symbol.declarations || [])[0];
    if (declaration && this.program.isSourceFileDefaultLibrary(declaration.getSourceFile()))
      return { global: symbol.getName() };
    return null;
  }

  /** The import a symbol comes from: `{ module, name, unresolved }`. */
  importSpecifier(symbol) {
    const declaration = (symbol.declarations || [])[0];
    if (!declaration) return null;
    let importDeclaration = null;
    let name = null;
    if (ts.isImportSpecifier(declaration)) {
      importDeclaration = declaration.parent.parent.parent;
      name = (declaration.propertyName || declaration.name).text;
    } else if (ts.isImportClause(declaration)) {
      importDeclaration = declaration.parent;
    } else if (ts.isNamespaceImport(declaration)) {
      importDeclaration = declaration.parent.parent;
    }
    if (!importDeclaration || !ts.isStringLiteral(importDeclaration.moduleSpecifier)) return null;
    const module = importDeclaration.moduleSpecifier.text;
    const resolved = this.checker.getSymbolAtLocation(importDeclaration.moduleSpecifier);
    return { module, name, unresolved: !resolved };
  }

  nameOf(resolved, fallback) {
    if (!resolved) return fallback;
    return resolved.project || resolved.external || resolved.global;
  }

  typeName(node) {
    if (!node) return null;
    if (ts.isTypeReferenceNode(node)) {
      const resolved = this.resolve(ts.isQualifiedName(node.typeName) ? node.typeName.right : node.typeName);
      return this.nameOf(resolved, node.typeName.getText());
    }
    return null;
  }

  receiverType(expression) {
    try {
      const type = this.checker.getNonNullableType(this.checker.getTypeAtLocation(expression));
      const symbol = type.getSymbol() || type.aliasSymbol;
      if (!symbol) return null;
      const fq = (symbol.declarations || []).map((d) => this.declarations.get(d)).find(Boolean);
      return fq || symbol.getName();
    } catch {
      return null;
    }
  }

  // -- metrics --------------------------------------------------------------------------------

  nesting(node, depth = 0) {
    let deepest = depth;
    const visit = (child, level) => {
      if (ts.isClassDeclaration(child) || ts.isClassExpression(child)) return;
      if (ts.isIfStatement(child)) {
        deepest = Math.max(deepest, level + 1);
        visit(child.expression, level);
        visit(child.thenStatement, level + 1);
        if (child.elseStatement) {
          // `else if` is a sibling branch of the same if, not a deeper one.
          if (ts.isIfStatement(child.elseStatement)) visit(child.elseStatement, level);
          else visit(child.elseStatement, level + 1);
        }
        return;
      }
      const nested = NESTING.has(child.kind);
      if (nested) deepest = Math.max(deepest, level + 1);
      ts.forEachChild(child, (grand) => visit(grand, nested ? level + 1 : level));
    };
    ts.forEachChild(node, (child) => visit(child, depth));
    return deepest;
  }

  /** Metrics of one function-like node (function, method, constructor, accessor, arrow function). */
  methodMetrics(node) {
    const body = node;
    let cyclomatic = 1;
    let typeChecks = 0;
    const reads = new Set();
    const writes = new Set();
    const instantiates = new Set();
    const throws = new Set();
    const called = new Set();
    const thrown = new Set();
    walk(body, (child) => {
      if (ts.isThrowStatement(child) && child.expression && ts.isNewExpression(child.expression)) {
        thrown.add(child.expression);
        const name = this.nameOf(this.resolve(child.expression.expression), child.expression.expression.getText());
        if (name) throws.add(name);
      }
    });
    walk(body, (child) => {
      if (BRANCHES.has(child.kind)) cyclomatic += 1;
      else if (ts.isCaseClause(child)) cyclomatic += 1;
      else if (ts.isBinaryExpression(child)) {
        if (LOGICAL.has(child.operatorToken.kind)) cyclomatic += 1;
        if (child.operatorToken.kind === ts.SyntaxKind.InstanceOfKeyword) typeChecks += 1;
        if (EQUALITY.has(child.operatorToken.kind)
            && (ts.isTypeOfExpression(child.left) || ts.isTypeOfExpression(child.right))) typeChecks += 1;
      }
      if (ts.isPropertyAccessExpression(child) && child.expression.kind === ts.SyntaxKind.ThisKeyword) {
        const name = child.name.text;
        const parent = child.parent;
        const written = (ts.isBinaryExpression(parent) && parent.left === child && isAssignment(parent.operatorToken.kind))
          || ((ts.isPrefixUnaryExpression(parent) || ts.isPostfixUnaryExpression(parent))
              && (parent.operator === ts.SyntaxKind.PlusPlusToken || parent.operator === ts.SyntaxKind.MinusMinusToken))
          || ts.isDeleteExpression(parent);
        const isCallee = ts.isCallExpression(parent) && parent.expression === child;
        if (written) writes.add(name);
        else if (!isCallee) reads.add(name);
      }
      if (ts.isNewExpression(child) && !thrown.has(child)) {
        const name = this.nameOf(this.resolve(child.expression), null);
        if (name) instantiates.add(name);
      }
      if (ts.isCallExpression(child) || ts.isNewExpression(child)) {
        const resolved = this.resolve(child.expression);
        if (resolved?.project) called.add(resolved.project);
      }
    });
    const parameters = (node.parameters || [])
      .filter((parameter) => !(ts.isIdentifier(parameter.name) && parameter.name.text === "this"));
    return {
      cyclomatic,
      max_nesting: this.nesting(body),
      param_count: parameters.length,
      reads_properties: [...reads].sort(),
      writes_properties: [...writes].sort(),
      type_checks: typeChecks,
      instantiates: [...instantiates].sort(),
      throws: [...throws].sort(),
      called: [...called].sort(),
    };
  }

  constructorDependencies(classNode) {
    const constructor = classNode.members.find((member) => ts.isConstructorDeclaration(member));
    if (!constructor) return [];
    const out = [];
    for (const parameter of constructor.parameters) {
      if (!ts.isIdentifier(parameter.name)) continue;
      const type = this.typeName(parameter.type);
      if (type) out.push({ name: parameter.name.text, type });
    }
    return out;
  }

  heritage(classNode, token) {
    const out = [];
    for (const clause of classNode.heritageClauses || []) {
      if (clause.token !== token) continue;
      for (const item of clause.types) {
        const name = this.nameOf(this.resolve(item.expression), item.expression.getText());
        if (name) out.push(name);
      }
    }
    return out;
  }

  // -- chunks ---------------------------------------------------------------------------------

  modifiers(node) {
    const flags = ts.canHaveModifiers(node) ? (ts.getModifiers(node) || []) : [];
    const out = flags.map((modifier) => MODIFIERS[modifier.kind]).filter(Boolean);
    const statement = ts.isVariableDeclaration(node) ? node.parent?.parent : null;
    if (statement && ts.isVariableStatement(statement))
      for (const modifier of ts.getModifiers(statement) || []) if (MODIFIERS[modifier.kind]) out.push(MODIFIERS[modifier.kind]);
    return [...new Set(out)];
  }

  signature(node, sourceFile) {
    const target = node;
    const body = target.body || target.initializer?.body;
    const end = body ? body.getStart(sourceFile) : target.getEnd();
    return sourceFile.text.slice(target.getStart(sourceFile), end).replace(/\s+/g, " ").trim().slice(0, 300);
  }

  docblock(node, sourceFile) {
    const owner = ts.isVariableDeclaration(node) ? node.parent.parent : node;
    const docs = ts.getJSDocCommentsAndTags(owner).filter((item) => ts.isJSDoc(item));
    return docs.map((doc) => doc.getText(sourceFile)).join("\n").slice(0, 2000);
  }

  chunk(unit, file, relative) {
    const { sourceFile, module } = file;
    const node = unit.node;
    const start = this.line(sourceFile, node.getStart(sourceFile));
    const end = this.line(sourceFile, node.getEnd());
    const fullCode = sourceFile.text.slice(node.getStart(sourceFile), node.getEnd());
    const docblock = this.docblock(node, sourceFile);
    const modifiers = this.modifiers(node);
    const classFqn = unit.cls ? `${module}\\${unit.cls}` : unit.fq;
    const base = {
      node_type: unit.kind,
      fq_symbol_name: unit.fq,
      metric_schema: METRIC_SCHEMA,
      content_hash: sha256(fullCode),
      imports: file.imports,
      file_path: relative,
      type: unit.kind,
      language: languageOf(relative),
      origin: "ts-facts",
      name: unit.name.slice(0, 120),
      class: unit.cls,
      class_fqn: classFqn,
      namespace: module,
      file: relative,
      start_line: start,
      end_line: end,
      modifiers,
      parameters: [],
      return_type: null,
      calls: [],
      callers: [],
      has_docblock: docblock.length > 0,
      docblock,
      signature: this.signature(node, sourceFile),
      code: fullCode.slice(0, MAX_CODE_CHARS),
      loc: Math.max(1, end - start + 1),
    };
    if (unit.kind === "class") {
      return { ...base, extends: this.heritage(node, ts.SyntaxKind.ExtendsKeyword),
        implements: this.heritage(node, ts.SyntaxKind.ImplementsKeyword),
        constructor_dependencies: this.constructorDependencies(node) };
    }
    const fn = ts.isVariableDeclaration(node) || ts.isPropertyDeclaration(node) ? node.initializer : node;
    const metrics = this.methodMetrics(fn);
    const { called, ...rest } = metrics;
    const chunk = {
      ...base, ...rest,
      parameters: (fn.parameters || []).map((parameter) => parameter.getText(sourceFile).slice(0, 120)),
      return_type: fn.type ? fn.type.getText(sourceFile).slice(0, 160) : null,
      calls: called.slice(0, MAX_CALLS),
      called_symbols: called.filter((name) => name.includes("::")).slice(0, MAX_CALLS),
    };
    if (unit.kind === "method") {
      const isPrivate = modifiers.includes("private") || (node.name && ts.isPrivateIdentifier(node.name));
      chunk.parent_symbol = classFqn;
      chunk.method_name = unit.name;
      chunk.visibility = isPrivate ? "private" : modifiers.includes("protected") ? "protected" : "public";
    }
    return chunk;
  }

  // -- sites ----------------------------------------------------------------------------------

  receiver(expression) {
    if (expression.kind === ts.SyntaxKind.ThisKeyword) return "this";
    if (ts.isIdentifier(expression)) return `var:${expression.text}`;
    return "expr";
  }

  sites(file, relative) {
    const { sourceFile } = file;
    const calls = [];
    const inputs = [];
    const scopes = [];
    for (const unit of file.units) if (unit.kind !== "class") scopes.push(unit);
    const scopeOf = (position) => {
      let best = null;
      for (const unit of scopes) {
        if (unit.node.getStart(sourceFile) <= position && position < unit.node.getEnd()) best = unit.fq;
      }
      return best;
    };
    const push = (list, item) => {
      if (calls.length + inputs.length < MAX_SITES_PER_FILE) list.push(item);
    };
    const visit = (node) => {
      const line = () => this.line(sourceFile, node.getStart(sourceFile));
      if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
        const callee = node.expression;
        const resolved = this.resolve(callee);
        let site;
        if (ts.isNewExpression(node)) {
          site = { kind: "new", name: this.nameOf(resolved, callee.getText(sourceFile).slice(0, 160)), class: null,
            receiver: null, receiver_type: null };
        } else if (ts.isPropertyAccessExpression(callee)) {
          const owner = resolved?.project?.includes("::") ? resolved.project.split("::")[0] : null;
          site = { kind: "method", name: callee.name.text, class: owner, receiver: this.receiver(callee.expression),
            receiver_type: this.receiverType(callee.expression) };
        } else {
          site = { kind: "function", name: ts.isIdentifier(callee) ? callee.text : callee.getText(sourceFile).slice(0, 160),
            class: null, receiver: null, receiver_type: null };
        }
        // The resolved callee (`child_process.exec`, a project symbol), for models that name a package export.
        if (!ts.isNewExpression(node) && (resolved?.project || resolved?.external))
          site.symbol = resolved.project || resolved.external;
        push(calls, { ...site, line: line(), scope: scopeOf(node.getStart(sourceFile)) });
      } else if (ts.isBinaryExpression(node) && isAssignment(node.operatorToken.kind)
                 && ts.isPropertyAccessExpression(node.left) && node.left.expression.kind !== ts.SyntaxKind.ThisKeyword) {
        push(calls, { kind: "property_write", name: node.left.name.text, class: null,
          receiver: this.receiver(node.left.expression), receiver_type: this.receiverType(node.left.expression),
          line: line(), scope: scopeOf(node.getStart(sourceFile)) });
      } else if (ts.isPropertyAccessExpression(node) && !(ts.isCallExpression(node.parent) && node.parent.expression === node)
                 && !(ts.isBinaryExpression(node.parent) && node.parent.left === node && isAssignment(node.parent.operatorToken.kind))) {
        // A read of a platform object's property (Location.search, Document.cookie): the plugins'
        // reachability models decide which are inputs.
        const type = this.receiverType(node.expression);
        const declaration = this.checker.getSymbolAtLocation(node.name)?.declarations?.[0];
        if (type && declaration && this.program.isSourceFileDefaultLibrary(declaration.getSourceFile()))
          push(inputs, { kind: "platform_property", name: `${type}.${node.name.text}`, line: line(),
            scope: scopeOf(node.getStart(sourceFile)) });
      }
      ts.forEachChild(node, visit);
    };
    ts.forEachChild(sourceFile, visit);
    return { path: relative, calls, inputs };
  }

  // -- imports --------------------------------------------------------------------------------

  imports(file, relative) {
    const out = new Set();
    for (const statement of file.sourceFile.statements) {
      if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
      const module = statement.moduleSpecifier.text;
      // A file without exports has no module symbol, so the resolution itself says whether a file was found.
      const place = this.resolutions.get(file.sourceFile.fileName)?.get(module);
      if (place || namesProjectFile(module, this.optionsFor(file.sourceFile.fileName))) {
        this.localImportCount += 1;
        const extension = relative.slice(relative.lastIndexOf(".")).toLowerCase();
        const language = extension === ".vue" ? "vue" : extension.startsWith(".ts") ? "typescript" : "javascript";
        const counted = (this.localImportsByLanguage[language] ??= { total: 0, unresolved: 0 });
        counted.total += 1;
        if (!place) counted.unresolved += 1;
        if (!place) this.note(this.unresolvedLocalImports, "unresolvedLocalImportCount",
          { file: relative, line: this.line(file.sourceFile, statement.getStart(file.sourceFile)), module: module.slice(0, 160) });
      }
      const resolved = this.checker.getSymbolAtLocation(statement.moduleSpecifier);
      if (!resolved) {
        this.note(this.unresolvedImports, "unresolvedImportCount",
          { file: relative, line: this.line(file.sourceFile, statement.getStart(file.sourceFile)), module: module.slice(0, 160) });
        out.add(module);
        continue;
      }
      const declaration = (resolved.declarations || [])[0];
      const target = declaration && this.realPath.get(declaration.getSourceFile().fileName);
      out.add(target ? moduleName(target) : module);
    }
    return [...out].sort();
  }

  // -- run ------------------------------------------------------------------------------------

  run() {
    this.index();
    const chunks = [];
    const facts = [];
    for (const { relative } of this.files) {
      const file = this.byFile.get(relative);
      if (!file) continue;
      file.imports = this.imports(file, relative);
      for (const unit of file.units) chunks.push(this.chunk(unit, file, relative));
      facts.push(this.sites(file, relative));
    }
    return { chunks, facts };
  }
}
