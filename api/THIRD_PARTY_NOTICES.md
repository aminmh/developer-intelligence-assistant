# Third-party notices

Components bundled into the Developer Assistant images that are distributed to others.
Decision: `.archcore/code-quality/bundled-security-rules-are-redistributable.adr.md`.
Regenerate the Psalm table from `Python-Service/php/psalm/composer.lock` whenever it changes.

## Psalm taint analysis (analyzer worker and API image, `/opt/psalm`)

Installed unmodified from Packagist at the versions below. Each package's full licence text ships in
`/opt/psalm/vendor/<package>/` inside the image.

| Package | Version | Licence | Source |
|---|---|---|---|
| amphp/amp | v3.1.3 | MIT | https://github.com/amphp/amp.git |
| amphp/byte-stream | v2.1.3 | MIT | https://github.com/amphp/byte-stream.git |
| amphp/cache | v2.0.1 | MIT | https://github.com/amphp/cache.git |
| amphp/dns | v2.4.2 | MIT | https://github.com/amphp/dns.git |
| amphp/parallel | v2.4.0 | MIT | https://github.com/amphp/parallel.git |
| amphp/parser | v1.1.1 | MIT | https://github.com/amphp/parser.git |
| amphp/pipeline | v1.2.7 | MIT | https://github.com/amphp/pipeline.git |
| amphp/process | v2.1.2 | MIT | https://github.com/amphp/process.git |
| amphp/serialization | v1.1.0 | MIT | https://github.com/amphp/serialization.git |
| amphp/socket | v2.4.2 | MIT | https://github.com/amphp/socket.git |
| amphp/sync | v2.3.1 | MIT | https://github.com/amphp/sync.git |
| composer/pcre | 3.4.0 | MIT | https://github.com/composer/pcre.git |
| composer/semver | 3.6.0 | MIT | https://github.com/composer/semver.git |
| composer/xdebug-handler | 3.0.5 | MIT | https://github.com/composer/xdebug-handler.git |
| danog/advanced-json-rpc | v3.2.3 | ISC | https://github.com/danog/php-advanced-json-rpc.git |
| daverandom/libdns | v2.1.0 | MIT | https://github.com/DaveRandom/LibDNS.git |
| dnoegel/php-xdg-base-dir | v0.1.1 | MIT | https://github.com/dnoegel/php-xdg-base-dir.git |
| doctrine/deprecations | 1.2.0 | MIT | https://github.com/doctrine/deprecations.git |
| felixfbecker/language-server-protocol | v1.5.3 | ISC | https://github.com/felixfbecker/php-language-server-protocol.git |
| fidry/cpu-core-counter | 1.4.1 | MIT | https://github.com/theofidry/cpu-core-counter.git |
| kelunik/certificate | v1.1.3 | MIT | https://github.com/kelunik/certificate.git |
| league/uri | 7.10.0 | MIT | https://github.com/thephpleague/uri.git |
| league/uri-interfaces | 7.10.0 | MIT | https://github.com/thephpleague/uri-interfaces.git |
| netresearch/jsonmapper | v5.0.1 | OSL-3.0 | https://github.com/cweiske/jsonmapper.git |
| nikic/php-parser | v5.9.0 | BSD-3-Clause | https://github.com/nikic/PHP-Parser.git |
| phpdocumentor/reflection-common | 2.2.1 | MIT | https://github.com/phpDocumentor/ReflectionCommon.git |
| phpdocumentor/reflection-docblock | 6.0.3 | MIT | https://github.com/phpDocumentor/ReflectionDocBlock.git |
| phpdocumentor/type-resolver | 2.1.0 | MIT | https://github.com/phpDocumentor/TypeResolver.git |
| phpstan/phpdoc-parser | 2.4.1 | MIT | https://github.com/phpstan/phpdoc-parser.git |
| psr/container | 2.0.2 | MIT | https://github.com/php-fig/container.git |
| psr/http-factory | 1.1.0 | MIT | https://github.com/php-fig/http-factory.git |
| psr/http-message | 2.0 | MIT | https://github.com/php-fig/http-message.git |
| psr/log | 3.0.2 | MIT | https://github.com/php-fig/log.git |
| revolt/event-loop | v1.0.9 | MIT | https://github.com/revoltphp/event-loop.git |
| sebastian/diff | 9.0.1 | BSD-3-Clause | https://github.com/sebastianbergmann/diff.git |
| spatie/array-to-xml | 3.4.4 | MIT | https://github.com/spatie/array-to-xml.git |
| symfony/console | v8.1.11 | MIT | https://github.com/symfony/console.git |
| symfony/deprecation-contracts | v3.8.1 | MIT | https://github.com/symfony/deprecation-contracts.git |
| symfony/filesystem | v8.1.11 | MIT | https://github.com/symfony/filesystem.git |
| symfony/polyfill-ctype | v1.37.0 | MIT | https://github.com/symfony/polyfill-ctype.git |
| symfony/polyfill-intl-grapheme | v1.43.3 | MIT | https://github.com/symfony/polyfill-intl-grapheme.git |
| symfony/polyfill-intl-normalizer | v1.43.0 | MIT | https://github.com/symfony/polyfill-intl-normalizer.git |
| symfony/polyfill-mbstring | v1.43.3 | MIT | https://github.com/symfony/polyfill-mbstring.git |
| symfony/polyfill-php84 | v1.43.0 | MIT | https://github.com/symfony/polyfill-php84.git |
| symfony/polyfill-php85 | v1.44.0 | MIT | https://github.com/symfony/polyfill-php85.git |
| symfony/service-contracts | v3.8.1 | MIT | https://github.com/symfony/service-contracts.git |
| symfony/string | v8.1.10 | MIT | https://github.com/symfony/string.git |
| vimeo/psalm | 6.20.5 | MIT | https://github.com/vimeo/psalm.git |
| webmozart/assert | 2.5.1 | MIT | https://github.com/webmozarts/assert.git |

`netresearch/jsonmapper` is licensed under the Open Software License 3.0 (OSL-3.0). It is shipped
unmodified; its source is available at the repository listed above, at the listed version. Any
modification must be published under OSL-3.0.

## In-house taint models and rules

- `Python-Service/app/agent/plugins/frameworks/*/psalm/taint.phpstub`: written for Developer Assistant from
  the public Laravel, Symfony and Doctrine APIs; no third-party stub content is copied.
- `Python-Service/app/code_quality/rules/builtin.yml`: written for Developer Assistant.

## Betterleaks history secret scan (analyzer worker and API image, `/usr/local/bin/betterleaks`)

Betterleaks 1.9.0 (MIT, Copyright (c) 2026 Zachary Rice), the official release binary from
https://github.com/betterleaks/betterleaks/releases/tag/v1.9.0, verified by SHA-256 and shipped
unmodified. Its licence text ships at `/usr/share/licenses/betterleaks/LICENSE`. Its detection rules are
the ones built into that release.

The binary statically links the Go modules listed in its `go.mod` at tag `v1.9.0`:

- MIT: Masterminds/semver, andybalholm/brotli, betterleaks/go-re2, charlievieth/fastwalk, dlclark/regexp2,
  expr-lang/expr, gitleaks/go-gitdiff, go-sprout/sprout, h2non/filetype, klauspost/pgzip, lucasjones/reggen,
  mattn/go-colorable, mattn/go-isatty, mholt/archives, mitchellh/copystructure, mitchellh/reflectwalk,
  pelletier/go-toml, pkoukk/tiktoken-go, rrethy/ahocorasick, rs/zerolog, shurcooL/githubv4,
  shurcooL/graphql, spf13/cast, stretchr/testify, wasilibs/wazero-helpers
- BSD-2-Clause / BSD-3-Clause / ISC / 0BSD: STARRY-S/zip, bodgit/plumbing, bodgit/sevenzip, bodgit/windows,
  dario.cat/mergo, davecgh/go-spew, dsnet/compress, fatih/semgroup, google/go-cmp, google/go-github,
  google/go-querystring, google/uuid, klauspost/compress (with Apache-2.0 and MIT parts),
  mikelolasagasti/xz, nwaples/rardecode, pierrec/lz4, pmezard/go-difflib, rogpeppe/go-internal,
  spf13/pflag, ulikunitz/xz, golang.org/x/{crypto,exp,sync,sys,text}, gopkg.in/check.v1
- Apache-2.0: go4.org, inconshreveable/mousetrap, minio/minlz, sorairolake/lzip-go, spf13/afero,
  spf13/cobra, tetratelabs/wazero; go.yaml.in/yaml/v3 and gopkg.in/yaml.v3 (MIT and Apache-2.0)
- MPL-2.0: hashicorp/go-version 1.7.0 and hashicorp/golang-lru/v2 2.0.7, unmodified; their source is at
  https://github.com/hashicorp/go-version and https://github.com/hashicorp/golang-lru at those versions.

Regenerate this list from the release's `go.mod` whenever `BETTERLEAKS_VERSION` changes.

## phrost PHP language server (analyzer worker and API image, `/usr/local/bin/phrost`)

phrost 0.1.6 (MIT or Apache-2.0, Copyright (c) 2026 Korob Labs), the official release binary from
https://github.com/koroblabs/phrost/releases/tag/v0.1.6, verified by SHA-256 and shipped unmodified. Its licence texts,
notice and the licences of the Rust crates compiled into it ship in `/usr/share/licenses/phrost/`.

## argument-resolver PHP package (repository, API image and analyzer worker, `/opt/php-lsp/vendor/dantleech/argument-resolver`)

`dantleech/argument-resolver` 1.1.0 by Daniel Leech, which phpactor needs. Its files `composer.json`, `README.md` and
`lib/` are copied unmodified into `Python-Service/php/lsp/packages/argument-resolver/` from commit
`e34fabf7d6e53e5194f745ad069c4a87cc4b34cc` of https://gitlab.com/dantleech/argument-resolver, its only source: gitlab.com
refuses some regions, and the image could not be built there. Its `composer.json` declares the MIT licence; the
repository holds no separate licence file:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
> documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
> rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
> permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
> Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
> WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
> COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
> OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## Built-in embedding model (API image, `/opt/blink-code`)

`blink-code-16M` by Minish (minishlab), revision `7cdb353564dc53be1fb7e039f4bb9ad793cec015`, from
https://huggingface.co/minishlab/blink-code-16M, verified by SHA-256 and shipped unmodified (`model.safetensors` and
`tokenizer.json`). Its model card declares the MIT licence; the repository holds no separate licence file:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
> documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
> rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
> permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
> Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
> WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
> COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
> OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## ts-facts producer (API image and analyzer worker, `/opt/ts-facts`)

The JS/TS/Vue fact producer and the ESLint runner for the frontend rules (`Python-Service/node/ts-facts`, spec
`.archcore/code-quality/language-fact-producers.spec.md`, rules 35-37). Its dependencies are installed unmodified from npm
with `npm ci --ignore-scripts --omit=dev` from `Python-Service/node/ts-facts/package-lock.json`; each package's
licence text ships in `/opt/ts-facts/node_modules/<package>/`. Regenerate this table whenever the lock file changes.

| Package | Version | Licence | Source |
|---|---|---|---|
| @angular-eslint/bundled-angular-compiler | 22.8.0 | MIT | https://github.com/angular-eslint/angular-eslint.git |
| @angular-eslint/eslint-plugin-template | 22.8.0 | MIT | https://github.com/angular-eslint/angular-eslint.git |
| @angular-eslint/template-parser | 22.8.0 | MIT | https://github.com/angular-eslint/angular-eslint.git |
| @angular-eslint/utils | 22.8.0 | MIT | https://github.com/angular-eslint/angular-eslint.git |
| @babel/helper-string-parser | 7.29.17 | MIT | https://github.com/babel/babel.git |
| @babel/helper-validator-identifier | 7.29.17 | MIT | https://github.com/babel/babel.git |
| @babel/parser | 7.29.18 | MIT | https://github.com/babel/babel.git |
| @babel/types | 7.29.18 | MIT | https://github.com/babel/babel.git |
| @eslint-community/eslint-utils | 4.10.1 | MIT | https://github.com/eslint-community/eslint-utils |
| @eslint-community/regexpp | 4.12.4 | MIT | https://github.com/eslint-community/regexpp |
| @eslint/config-array | 0.21.2 | Apache-2.0 | https://github.com/eslint/rewrite.git |
| @eslint/config-helpers | 0.4.2 | Apache-2.0 | https://github.com/eslint/rewrite.git |
| @eslint/core | 0.17.0 | Apache-2.0 | https://github.com/eslint/rewrite.git |
| @eslint/eslintrc | 3.3.7 | MIT | https://github.com/eslint/eslintrc |
| @eslint/js | 9.39.5 | MIT | https://github.com/eslint/eslint.git |
| @eslint/object-schema | 2.1.7 | Apache-2.0 | https://github.com/eslint/rewrite.git |
| @eslint/plugin-kit | 0.4.1 | Apache-2.0 | https://github.com/eslint/rewrite.git |
| @humanfs/core | 0.19.2 | Apache-2.0 | https://github.com/humanwhocodes/humanfs.git |
| @humanfs/node | 0.16.8 | Apache-2.0 | https://github.com/humanwhocodes/humanfs.git |
| @humanfs/types | 0.15.0 | Apache-2.0 | https://github.com/humanwhocodes/humanfs.git |
| @humanwhocodes/module-importer | 1.0.1 | Apache-2.0 | https://github.com/humanwhocodes/module-importer.git |
| @humanwhocodes/retry | 0.4.3 | Apache-2.0 | https://github.com/humanwhocodes/retry.git |
| @isaacs/nonrecursive-glob-match | 1.1.0 | BlueOak-1.0.0 | https://www.npmjs.com/package/@isaacs/nonrecursive-glob-match |
| @jridgewell/sourcemap-codec | 1.6.0 | MIT | https://github.com/jridgewell/sourcemaps.git |
| @types/esrecurse | 4.3.1 | MIT | https://github.com/DefinitelyTyped/DefinitelyTyped.git |
| @types/estree | 1.0.11 | MIT | https://github.com/DefinitelyTyped/DefinitelyTyped.git |
| @types/json-schema | 7.0.15 | MIT | https://github.com/DefinitelyTyped/DefinitelyTyped.git |
| @typescript-eslint/parser | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/project-service | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/scope-manager | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/tsconfig-utils | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/types | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/typescript-estree | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/utils | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @typescript-eslint/visitor-keys | 8.75.0 | MIT | https://github.com/typescript-eslint/typescript-eslint.git |
| @vue/compiler-core | 3.5.46 | MIT | https://github.com/vuejs/core.git |
| @vue/compiler-dom | 3.5.46 | MIT | https://github.com/vuejs/core.git |
| @vue/compiler-sfc | 3.5.46 | MIT | https://github.com/vuejs/core.git |
| @vue/compiler-ssr | 3.5.46 | MIT | https://github.com/vuejs/core.git |
| @vue/shared | 3.5.46 | MIT | https://github.com/vuejs/core.git |
| acorn | 8.19.1 | MIT | https://github.com/acornjs/acorn.git |
| acorn-jsx | 5.3.2 | MIT | https://github.com/acornjs/acorn-jsx |
| ajv | 6.15.0 | MIT | https://github.com/ajv-validator/ajv.git |
| ansi-styles | 4.3.0 | MIT | https://github.com/chalk/ansi-styles |
| argparse | 2.0.1 | Python-2.0 | https://github.com/nodeca/argparse |
| aria-query | 5.3.2 | Apache-2.0 | https://github.com/A11yance/aria-query.git |
| array-buffer-byte-length | 1.0.2 | MIT | https://github.com/inspect-js/array-buffer-byte-length.git |
| array-includes | 3.2.1 | MIT | git://github.com/es-shims/array-includes.git |
| array.prototype.findlast | 1.2.5 | MIT | https://github.com/es-shims/Array.prototype.findLast.git |
| array.prototype.flat | 1.3.3 | MIT | git://github.com/es-shims/Array.prototype.flat.git |
| array.prototype.flatmap | 1.3.3 | MIT | git://github.com/es-shims/Array.prototype.flatMap.git |
| array.prototype.tosorted | 1.1.4 | MIT | https://github.com/es-shims/Array.prototype.toSorted.git |
| arraybuffer.prototype.slice | 1.0.4 | MIT | https://github.com/es-shims/ArrayBuffer.prototype.slice.git |
| ast-types-flow | 0.0.8 | MIT | https://github.com/kyldvs/ast-types-flow.git |
| async-function | 1.0.0 | MIT | https://github.com/ljharb/async-function.git |
| available-typed-arrays | 1.0.7 | MIT | https://github.com/inspect-js/available-typed-arrays.git |
| axe-core | 4.14.1 | MPL-2.0 | https://github.com/dequelabs/axe-core.git |
| axobject-query | 4.1.0 | Apache-2.0 | https://github.com/A11yance/axobject-query.git |
| balanced-match | 1.0.2 | MIT | git://github.com/juliangruber/balanced-match.git |
| balanced-match | 4.0.4 | MIT | git://github.com/juliangruber/balanced-match.git |
| boolbase | 1.0.0 | ISC | https://github.com/fb55/boolbase |
| brace-expansion | 1.1.22 | MIT | git://github.com/juliangruber/brace-expansion.git |
| brace-expansion | 5.1.4 | MIT | https://github.com/juliangruber/brace-expansion.git |
| call-bind | 1.0.9 | MIT | https://github.com/ljharb/call-bind.git |
| call-bind-apply-helpers | 1.0.2 | MIT | https://github.com/ljharb/call-bind-apply-helpers.git |
| call-bound | 1.0.4 | MIT | https://github.com/ljharb/call-bound.git |
| callsites | 3.1.0 | MIT | https://github.com/sindresorhus/callsites |
| chalk | 4.1.2 | MIT | https://github.com/chalk/chalk |
| color-convert | 2.0.1 | MIT | https://github.com/Qix-/color-convert |
| color-name | 1.1.4 | MIT | git@github.com:colorjs/color-name.git |
| concat-map | 0.0.1 | MIT | git://github.com/substack/node-concat-map.git |
| cross-spawn | 7.1.2 | MIT | git@github.com:moxystudio/node-cross-spawn.git |
| damerau-levenshtein | 1.0.8 | BSD-2-Clause | https://github.com/tad-lispy/node-damerau-levenshtein.git |
| data-view-buffer | 1.0.2 | MIT | https://github.com/inspect-js/data-view-buffer.git |
| data-view-byte-length | 1.0.2 | MIT | https://github.com/inspect-js/data-view-byte-length.git |
| data-view-byte-offset | 1.0.1 | MIT | https://github.com/inspect-js/data-view-byte-offset.git |
| debug | 4.4.3 | MIT | git://github.com/debug-js/debug.git |
| deep-is | 0.1.4 | MIT | http://github.com/thlorenz/deep-is.git |
| define-data-property | 1.1.4 | MIT | https://github.com/ljharb/define-data-property.git |
| define-properties | 1.2.1 | MIT | git://github.com/ljharb/define-properties.git |
| doctrine | 2.1.0 | Apache-2.0 | https://github.com/eslint/doctrine |
| dunder-proto | 1.0.1 | MIT | https://github.com/es-shims/dunder-proto.git |
| emoji-regex | 9.2.2 | MIT | https://github.com/mathiasbynens/emoji-regex.git |
| entities | 7.0.1 | BSD-2-Clause | https://github.com/fb55/entities.git |
| es-abstract | 1.24.2 | MIT | git://github.com/ljharb/es-abstract.git |
| es-abstract-get | 1.0.0 | MIT | https://github.com/ljharb/es-abstract-get.git |
| es-define-property | 1.0.1 | MIT | https://github.com/ljharb/es-define-property.git |
| es-errors | 1.3.0 | MIT | https://github.com/ljharb/es-errors.git |
| es-iterator-helpers | 1.4.0 | MIT | https://github.com/es-shims/iterator-helpers.git |
| es-object-atoms | 1.1.2 | MIT | https://github.com/ljharb/es-object-atoms.git |
| es-set-tostringtag | 2.1.0 | MIT | https://github.com/es-shims/es-set-tostringtag.git |
| es-shim-unscopables | 1.1.0 | MIT | https://github.com/ljharb/es-shim-unscopables.git |
| es-to-primitive | 1.3.4 | MIT | git://github.com/ljharb/es-to-primitive.git |
| escape-string-regexp | 4.0.0 | MIT | https://github.com/sindresorhus/escape-string-regexp |
| eslint | 9.39.5 | MIT | https://github.com/eslint/eslint |
| eslint-plugin-jsx-a11y | 6.10.2 | MIT | https://github.com/jsx-eslint/eslint-plugin-jsx-a11y |
| eslint-plugin-react | 7.37.5 | MIT | https://github.com/jsx-eslint/eslint-plugin-react |
| eslint-plugin-vue | 10.13.0 | MIT | https://github.com/vuejs/eslint-plugin-vue.git |
| eslint-plugin-vuejs-accessibility | 2.6.3 | MIT | https://github.com/vue-a11y/eslint-plugin-vuejs-accessibility |
| eslint-scope | 8.4.0 | BSD-2-Clause | https://github.com/eslint/js.git |
| eslint-scope | 9.1.2 | BSD-2-Clause | https://github.com/eslint/js.git |
| eslint-visitor-keys | 3.4.3 | Apache-2.0 | https://github.com/eslint/eslint-visitor-keys |
| eslint-visitor-keys | 4.2.1 | Apache-2.0 | https://github.com/eslint/js.git |
| eslint-visitor-keys | 5.0.1 | Apache-2.0 | https://github.com/eslint/js.git |
| espree | 10.4.0 | BSD-2-Clause | https://github.com/eslint/js.git |
| esquery | 1.7.0 | BSD-3-Clause | https://github.com/estools/esquery.git |
| esrecurse | 4.3.0 | BSD-2-Clause | https://github.com/estools/esrecurse.git |
| estraverse | 5.3.0 | BSD-2-Clause | http://github.com/estools/estraverse.git |
| estree-walker | 2.0.2 | MIT | https://github.com/Rich-Harris/estree-walker |
| esutils | 2.0.3 | BSD-2-Clause | http://github.com/estools/esutils.git |
| fast-deep-equal | 3.1.3 | MIT | https://github.com/epoberezkin/fast-deep-equal.git |
| fast-json-stable-stringify | 2.1.0 | MIT | git://github.com/epoberezkin/fast-json-stable-stringify.git |
| fast-levenshtein | 2.0.6 | MIT | https://github.com/hiddentao/fast-levenshtein.git |
| fdir | 6.5.0 | MIT | https://github.com/thecodrr/fdir.git |
| file-entry-cache | 8.0.0 | MIT | https://github.com/jaredwray/file-entry-cache |
| find-up | 5.0.0 | MIT | https://github.com/sindresorhus/find-up |
| flat-cache | 4.0.1 | MIT | https://github.com/jaredwray/flat-cache |
| flatted | 3.6.1 | ISC | https://github.com/WebReflection/flatted.git |
| for-each | 0.3.5 | MIT | https://github.com/Raynos/for-each.git |
| function-bind | 1.1.2 | MIT | https://github.com/Raynos/function-bind.git |
| function.prototype.name | 1.2.0 | MIT | git://github.com/es-shims/Function.prototype.name.git |
| functions-have-names | 1.2.3 | MIT | https://github.com/inspect-js/functions-have-names.git |
| generator-function | 2.0.1 | MIT | https://github.com/TimothyGu/generator-function.git |
| get-intrinsic | 1.3.0 | MIT | https://github.com/ljharb/get-intrinsic.git |
| get-proto | 1.0.1 | MIT | https://github.com/ljharb/get-proto.git |
| get-symbol-description | 1.1.0 | MIT | https://github.com/inspect-js/get-symbol-description.git |
| glob-parent | 6.0.2 | ISC | https://github.com/gulpjs/glob-parent |
| globals | 14.0.0 | MIT | https://github.com/sindresorhus/globals |
| globals | 17.15.0 | MIT | https://github.com/sindresorhus/globals |
| globalthis | 1.0.4 | MIT | git://github.com/ljharb/System.global.git |
| gopd | 1.2.0 | MIT | https://github.com/ljharb/gopd.git |
| has-bigints | 1.1.0 | MIT | https://github.com/ljharb/has-bigints.git |
| has-flag | 4.0.0 | MIT | https://github.com/sindresorhus/has-flag |
| has-property-descriptors | 1.0.2 | MIT | https://github.com/inspect-js/has-property-descriptors.git |
| has-proto | 1.2.0 | MIT | https://github.com/inspect-js/has-proto.git |
| has-symbols | 1.1.0 | MIT | git://github.com/inspect-js/has-symbols.git |
| has-tostringtag | 1.0.2 | MIT | https://github.com/inspect-js/has-tostringtag.git |
| hasown | 2.0.4 | MIT | https://github.com/inspect-js/hasOwn.git |
| ignore | 5.3.2 | MIT | git@github.com:kaelzhang/node-ignore.git |
| import-fresh | 3.3.1 | MIT | https://github.com/sindresorhus/import-fresh |
| imurmurhash | 0.1.4 | MIT | https://github.com/jensyt/imurmurhash-js |
| internal-slot | 1.1.0 | MIT | https://github.com/ljharb/internal-slot.git |
| is-array-buffer | 3.0.5 | MIT | https://github.com/inspect-js/is-array-buffer.git |
| is-async-function | 2.1.1 | MIT | git://github.com/inspect-js/is-async-function.git |
| is-bigint | 1.1.0 | MIT | https://github.com/inspect-js/is-bigint.git |
| is-boolean-object | 1.2.2 | MIT | git://github.com/inspect-js/is-boolean-object.git |
| is-callable | 1.2.7 | MIT | git://github.com/inspect-js/is-callable.git |
| is-core-module | 2.18.0 | MIT | https://github.com/inspect-js/is-core-module.git |
| is-data-view | 1.0.2 | MIT | https://github.com/inspect-js/is-data-view.git |
| is-date-object | 1.1.0 | MIT | git://github.com/inspect-js/is-date-object.git |
| is-document.all | 1.0.0 | MIT | https://github.com/inspect-js/is-document.all.git |
| is-extglob | 2.1.1 | MIT | https://github.com/jonschlinkert/is-extglob |
| is-finalizationregistry | 1.1.1 | MIT | https://github.com/inspect-js/is-finalizationregistry.git |
| is-generator-function | 1.1.2 | MIT | git://github.com/inspect-js/is-generator-function.git |
| is-glob | 4.0.3 | MIT | https://github.com/micromatch/is-glob |
| is-map | 2.0.3 | MIT | https://github.com/inspect-js/is-map.git |
| is-negative-zero | 2.0.3 | MIT | git://github.com/inspect-js/is-negative-zero.git |
| is-number-object | 1.1.1 | MIT | git://github.com/inspect-js/is-number-object.git |
| is-regex | 1.2.1 | MIT | git://github.com/inspect-js/is-regex.git |
| is-set | 2.0.3 | MIT | https://github.com/inspect-js/is-set.git |
| is-shared-array-buffer | 1.0.4 | MIT | https://github.com/inspect-js/is-shared-array-buffer.git |
| is-string | 1.1.1 | MIT | git://github.com/inspect-js/is-string.git |
| is-symbol | 1.1.1 | MIT | git://github.com/inspect-js/is-symbol.git |
| is-typed-array | 1.1.15 | MIT | git://github.com/inspect-js/is-typed-array.git |
| is-weakmap | 2.0.2 | MIT | https://github.com/inspect-js/is-weakmap.git |
| is-weakref | 1.1.1 | MIT | https://github.com/inspect-js/is-weakref.git |
| is-weakset | 2.0.4 | MIT | https://github.com/inspect-js/is-weakset.git |
| isarray | 2.0.5 | MIT | git://github.com/juliangruber/isarray.git |
| isexe | 2.0.0 | ISC | https://github.com/isaacs/isexe.git |
| iterator.prototype | 1.1.5 | MIT | https://github.com/ljharb/Iterator.prototype.git |
| js-tokens | 4.0.0 | MIT | https://github.com/lydell/js-tokens |
| js-yaml | 4.3.3 | MIT | https://github.com/nodeca/js-yaml |
| json-buffer | 3.0.1 | MIT | git://github.com/dominictarr/json-buffer.git |
| json-schema-traverse | 0.4.1 | MIT | https://github.com/epoberezkin/json-schema-traverse.git |
| json-stable-stringify-without-jsonify | 1.0.1 | MIT | git://github.com/samn/json-stable-stringify.git |
| jsx-ast-utils | 3.3.5 | MIT | https://github.com/jsx-eslint/jsx-ast-utils |
| keyv | 4.5.4 | MIT | https://github.com/jaredwray/keyv.git |
| language-subtag-registry | 0.3.23 | CC0-1.0 | https://github.com/mattcg/language-subtag-registry |
| language-tags | 1.0.9 | MIT | git://github.com/mattcg/language-tags.git |
| levn | 0.4.1 | MIT | git://github.com/gkz/levn.git |
| locate-path | 6.0.0 | MIT | https://github.com/sindresorhus/locate-path |
| lodash.merge | 4.6.2 | MIT | https://github.com/lodash/lodash |
| loose-envify | 1.4.0 | MIT | git://github.com/zertosh/loose-envify.git |
| magic-string | 0.30.21 | MIT | https://github.com/Rich-Harris/magic-string.git |
| math-intrinsics | 1.1.0 | MIT | https://github.com/es-shims/math-intrinsics.git |
| minimatch | 11.0.12 | BlueOak-1.0.0 | https://github.com/isaacs/minimatch.git |
| minimatch | 3.1.5 | ISC | git://github.com/isaacs/minimatch.git |
| ms | 2.1.3 | MIT | https://github.com/vercel/ms |
| nanoid | 3.3.20 | MIT | https://github.com/ai/nanoid |
| natural-compare | 1.4.0 | MIT | git://github.com/litejs/natural-compare-lite.git |
| node-exports-info | 1.6.2 | MIT | https://github.com/inspect-js/node-exports-info.git |
| nth-check | 2.1.1 | BSD-2-Clause | https://github.com/fb55/nth-check |
| object-assign | 4.1.1 | MIT | https://github.com/sindresorhus/object-assign |
| object-inspect | 1.14.0 | MIT | ssh://github.com/inspect-js/object-inspect.git |
| object-keys | 1.1.1 | MIT | git://github.com/ljharb/object-keys.git |
| object.assign | 4.1.7 | MIT | git://github.com/ljharb/object.assign.git |
| object.entries | 1.1.9 | MIT | git://github.com/es-shims/Object.entries.git |
| object.fromentries | 2.0.8 | MIT | git://github.com/es-shims/Object.fromEntries.git |
| object.values | 1.2.1 | MIT | git://github.com/es-shims/Object.values.git |
| optionator | 0.9.4 | MIT | git://github.com/gkz/optionator.git |
| own-keys | 1.0.2 | MIT | https://github.com/ljharb/own-keys.git |
| p-limit | 3.1.0 | MIT | https://github.com/sindresorhus/p-limit |
| p-locate | 5.0.0 | MIT | https://github.com/sindresorhus/p-locate |
| parent-module | 1.0.1 | MIT | https://github.com/sindresorhus/parent-module |
| path-exists | 4.0.0 | MIT | https://github.com/sindresorhus/path-exists |
| path-key | 3.1.1 | MIT | https://github.com/sindresorhus/path-key |
| path-parse | 1.0.7 | MIT | https://github.com/jbgutierrez/path-parse.git |
| picocolors | 1.1.1 | ISC | https://github.com/alexeyraspopov/picocolors |
| picomatch | 4.0.7 | MIT | https://github.com/micromatch/picomatch |
| possible-typed-array-names | 1.1.0 | MIT | https://github.com/ljharb/possible-typed-array-names.git |
| postcss | 8.5.34 | MIT | https://github.com/postcss/postcss |
| postcss-selector-parser | 7.2.1 | MIT | https://github.com/postcss/postcss-selector-parser.git |
| prelude-ls | 1.2.1 | MIT | git://github.com/gkz/prelude-ls.git |
| prop-types | 15.8.1 | MIT | https://github.com/facebook/prop-types |
| punycode | 2.3.1 | MIT | https://github.com/mathiasbynens/punycode.js.git |
| react-is | 16.13.1 | MIT | https://github.com/facebook/react.git |
| reflect.getprototypeof | 1.0.10 | MIT | https://github.com/es-shims/Reflect.getPrototypeOf.git |
| regexp.prototype.flags | 1.5.4 | MIT | git://github.com/es-shims/RegExp.prototype.flags.git |
| resolve | 2.0.0-next.7 | MIT | ssh://github.com/browserify/resolve.git |
| resolve-from | 4.0.0 | MIT | https://github.com/sindresorhus/resolve-from |
| safe-array-concat | 1.1.4 | MIT | https://github.com/ljharb/safe-array-concat.git |
| safe-push-apply | 1.0.0 | MIT | https://github.com/ljharb/safe-push-apply.git |
| safe-regex-test | 1.1.0 | MIT | https://github.com/ljharb/safe-regex-test.git |
| semver | 6.3.2 | ISC | https://github.com/npm/node-semver.git |
| semver | 7.8.6 | ISC | https://github.com/npm/node-semver.git |
| set-function-length | 1.2.2 | MIT | https://github.com/ljharb/set-function-length.git |
| set-function-name | 2.0.2 | MIT | https://github.com/ljharb/set-function-name.git |
| set-proto | 1.0.0 | MIT | https://github.com/ljharb/set-proto.git |
| shebang-command | 2.0.0 | MIT | https://github.com/kevva/shebang-command |
| shebang-regex | 3.0.0 | MIT | https://github.com/sindresorhus/shebang-regex |
| side-channel | 1.1.1 | MIT | https://github.com/ljharb/side-channel.git |
| side-channel-list | 1.0.1 | MIT | https://github.com/ljharb/side-channel-list.git |
| side-channel-map | 1.0.1 | MIT | https://github.com/ljharb/side-channel-map.git |
| side-channel-weakmap | 1.0.2 | MIT | https://github.com/ljharb/side-channel-weakmap.git |
| source-map-js | 1.3.0 | BSD-3-Clause | https://github.com/7rulnik/source-map-js |
| stop-iteration-iterator | 1.1.0 | MIT | https://github.com/ljharb/stop-iteration-iterator.git |
| string.prototype.includes | 2.0.1 | MIT | https://github.com/mathiasbynens/String.prototype.includes.git |
| string.prototype.matchall | 4.1.0 | MIT | https://github.com/es-shims/String.prototype.matchAll.git |
| string.prototype.repeat | 1.0.0 | MIT | https://github.com/mathiasbynens/String.prototype.repeat.git |
| string.prototype.trim | 1.2.11 | MIT | git://github.com/es-shims/String.prototype.trim.git |
| string.prototype.trimend | 1.0.10 | MIT | git://github.com/es-shims/String.prototype.trimEnd.git |
| string.prototype.trimstart | 1.0.8 | MIT | git://github.com/es-shims/String.prototype.trimStart.git |
| strip-json-comments | 3.1.1 | MIT | https://github.com/sindresorhus/strip-json-comments |
| supports-color | 7.2.0 | MIT | https://github.com/chalk/supports-color |
| supports-preserve-symlinks-flag | 1.0.0 | MIT | https://github.com/inspect-js/node-supports-preserve-symlinks-flag.git |
| tinyglobby | 0.2.17 | MIT | https://github.com/SuperchupuDev/tinyglobby.git |
| ts-api-utils | 2.5.0 | MIT | https://github.com/JoshuaKGoldberg/ts-api-utils |
| type-check | 0.4.0 | MIT | git://github.com/gkz/type-check.git |
| typed-array-buffer | 1.0.3 | MIT | https://github.com/inspect-js/typed-array-buffer.git |
| typed-array-byte-length | 1.0.3 | MIT | https://github.com/inspect-js/typed-array-byte-length.git |
| typed-array-byte-offset | 1.0.5 | MIT | https://github.com/inspect-js/typed-array-byte-offset.git |
| typed-array-length | 1.0.8 | MIT | https://github.com/inspect-js/typed-array-length.git |
| typescript | 6.0.3 | Apache-2.0 | https://github.com/microsoft/TypeScript.git |
| unbox-primitive | 1.1.0 | MIT | https://github.com/ljharb/unbox-primitive.git |
| uri-js | 4.4.1 | BSD-2-Clause | http://github.com/garycourt/uri-js |
| util-deprecate | 1.0.2 | MIT | git://github.com/TooTallNate/util-deprecate.git |
| vue-eslint-parser | 10.5.1 | MIT | https://github.com/vuejs/vue-eslint-parser.git |
| which | 2.0.2 | ISC | git://github.com/isaacs/node-which.git |
| which-boxed-primitive | 1.1.1 | MIT | https://github.com/inspect-js/which-boxed-primitive.git |
| which-builtin-type | 1.2.1 | MIT | https://github.com/inspect-js/which-builtin-type.git |
| which-collection | 1.0.2 | MIT | https://github.com/inspect-js/which-collection.git |
| which-typed-array | 1.1.24 | MIT | git://github.com/inspect-js/which-typed-array.git |
| word-wrap | 1.2.5 | MIT | https://github.com/jonschlinkert/word-wrap |
| xml-name-validator | 5.0.0 | Apache-2.0 | https://github.com/jsdom/xml-name-validator |
| yocto-queue | 0.1.0 | MIT | https://github.com/sindresorhus/yocto-queue |

`axe-core` (MPL-2.0, a dependency of `eslint-plugin-jsx-a11y`) ships unmodified with its source in
`/opt/ts-facts/node_modules/axe-core/`, which satisfies MPL-2.0 for redistribution.

## Node.js runtime (API image and analyzer worker, `/opt/node`)

Node.js 24.22.1 from https://nodejs.org/dist/, verified by SHA-256 per architecture in both Dockerfiles. MIT
licence; the licences of the components it bundles (npm, V8, ICU, OpenSSL and others) are in
`/opt/node/LICENSE` inside the image.

## Live checks: k6 (API image, `/usr/local/bin/k6`)

k6 0.54.0, copied unmodified from the `grafana/k6:0.54.0` image (`Python-Service/Dockerfile`). Licence AGPL-3.0.
The API runs it as a separate process for benchmarks and for live Performance in assessments
(`.archcore/code-quality/live-target-evidence.spec.md`); no k6 code is linked into Developer Assistant.
Whoever redistributes the API image must offer k6's corresponding source: the unmodified source of this
release is https://github.com/grafana/k6/tree/v0.54.0, and its licence is in that tree's `LICENSE.md`.

## Live checks: scanner container (optional Compose profile `scanner`, not in the default install)

Tools for level 2 active testing and browser audits run only in the optional scanner image, built from
`scanner/Dockerfile`; the egress proxy is built from `scanner/Dockerfile.egress` and uses only the Python
standard library. Base images are pinned by digest through the `LIVE_SCANNER_ZAP_DIGEST` and
`LIVE_EGRESS_PYTHON_DIGEST` build arguments; the build fails until they are set. The running image reports the
versions it holds at `/versions`, and each report records them.

| Component | Version | Licence | Source | Use |
|---|---|---|---|---|
| ZAP (Zed Attack Proxy), base image `ghcr.io/zaproxy/zaproxy` | 2.16.1 | Apache-2.0 | https://github.com/zaproxy/zaproxy | Level 2 active scan from an automation plan |
| Schemathesis | 4.0.3 | MIT | https://github.com/schemathesis/schemathesis | Level 2 schema-based fuzzing |
| Lighthouse | 12.6.1 | Apache-2.0 | https://github.com/GoogleChrome/lighthouse | Browser audits |
| Chromium (headless), Debian package of the base image | as packaged | BSD-3-Clause, with the third-party licences listed in its `about:credits` | https://chromium.googlesource.com/chromium/src | Browser for Lighthouse; Google Chrome is not bundled |
| Node.js, Debian package of the base image | as packaged | MIT | https://github.com/nodejs/node | Runs Lighthouse |
| Python 3.12 Alpine image | 3.12 | PSF-2.0 | https://github.com/python/cpython | Egress proxy |
