---
title: "JavaScript and TypeScript Facts Come from Tree-sitter; Express, NestJS and Next.js Are Plugins"
status: accepted
tags:
  - "api"
  - "regression"
  - "frontend"
---

## Context

The bootstrapper must cover JavaScript back ends (Express, NestJS, Next.js API routes) as it covers PHP and Python (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md). The framework-knowledge ADR (@.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md) allows a language's compiler or Tree-sitter queries for facts. The service already ships `tree-sitter-language-pack` and uses it for the front-end UI map (@api/Python-Service/app/projects/ui_source/parsing.py). The app must never run project code.

## Decision

1. A `javascript` language plugin reads `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.mts` and `.cts` files with Tree-sitter into per-revision facts (@api/Python-Service/app/agent/core/js_facts.py): ES and CommonJS imports resolved to project files, exports, and top-level declarations. `node_modules` and build output are skipped.
2. The plugin provides `TEST_CONVENTIONS` (Jest, Vitest, Mocha, node:test, Playwright) and `INSTALLED_PACKAGES` from `package-lock.json`, `pnpm-lock.yaml` or `yarn.lock`, read through the dependency scanner.
3. Express, NestJS and Next.js are framework plugins: Express routes from `express()`/`Router()` objects, `use` mounts and `route()` chains; NestJS from `@Controller` and method decorators under `setGlobalPrefix`; Next.js from `app/**/route` exports and `pages/api` files.
4. NestJS projects are not also profiled as Express, though they depend on it.
5. Facts stay in memory per revision context, as for Python.

## Alternatives

- **The TypeScript compiler API.** Exact types and module resolution, but it needs Node in the Python image and a project-specific `tsconfig` setup. Rejected for now; Tree-sitter reads syntax well enough for routes.
- **Running the app to list routes** (Express's router stack, Nest's `RouterExplorer`). Rejected by the no-execution rule.

## Consequences

- Routes built in loops, mounted from packages, or registered through `RouterModule` are not seen. HAR import still covers them.
- Path aliases other than `@/` and `~/` are not resolved, so routers imported through them are not mounted under their prefix.
- Handler names are display names (`list`, `UsersController::findOne`, `app/api/orders/route.ts::GET`); the impact walk cannot yet match them to JavaScript symbols.
- Proposed 2026-12-19; `draft` until the user accepts it.
