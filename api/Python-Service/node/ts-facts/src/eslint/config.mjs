// The application-owned ESLint flat configuration (spec rules 35-37). No project configuration is
// ever read: the runner passes this array with configuration lookup off and inline configuration off.
// Each rule here replaces an in-house rule of app/code_quality/frontend_checks.py; the Python table
// ESLINT_RULES maps each to its Code Quality area and severity.
import angularTemplate from "@angular-eslint/eslint-plugin-template";
import angularTemplateParser from "@angular-eslint/template-parser";
import tsParser from "@typescript-eslint/parser";
import jsxA11y from "eslint-plugin-jsx-a11y";
import react from "eslint-plugin-react";
import vue from "eslint-plugin-vue";
import vueA11y from "eslint-plugin-vuejs-accessibility";
import vueParser from "vue-eslint-parser";
import { directives } from "./directives.mjs";

const SCRIPT_RULES = {
  "no-eval": "error",
  "no-new-func": "error",
};

const JSX_RULES = {
  "react/jsx-key": "error",
  "react/no-danger": "error",
  "react/no-array-index-key": "error",
  "jsx-a11y/alt-text": "error",
  "jsx-a11y/click-events-have-key-events": "error",
  "jsx-a11y/no-static-element-interactions": "error",
  "jsx-a11y/tabindex-no-positive": "error",
};

const VUE_RULES = {
  "vue/no-v-html": "error",
  "vue/require-v-for-key": "error",
  "vuejs-accessibility/alt-text": "error",
  "vuejs-accessibility/click-events-have-key-events": "error",
  "vuejs-accessibility/tabindex-no-positive": "error",
};

const ANGULAR_TEMPLATE_RULES = {
  "@angular-eslint/template/alt-text": "error",
  "@angular-eslint/template/click-events-have-key-events": "error",
  "@angular-eslint/template/interactive-supports-focus": "error",
  "@angular-eslint/template/no-positive-tabindex": "error",
  "@angular-eslint/template/use-track-by-function": "error",
};

export const RULE_IDS = Object.freeze([...Object.keys(SCRIPT_RULES), ...Object.keys(JSX_RULES),
  ...Object.keys(VUE_RULES), ...Object.keys(ANGULAR_TEMPLATE_RULES)].sort());

const DIRECTIVES = { "da/disable-directives": "error" };
const plugins = { react, "jsx-a11y": jsxA11y, da: { rules: { "disable-directives": directives } } };
const jsxOptions = { ecmaVersion: "latest", sourceType: "module", parserOptions: { ecmaFeatures: { jsx: true } } };

export const config = [
  {
    // A fixed React version: "detect" would read the project's node_modules.
    settings: { react: { version: "999.999.999" } },
    linterOptions: { noInlineConfig: true, reportUnusedDisableDirectives: "off" },
  },
  {
    files: ["**/*.{js,mjs,cjs,jsx}"],
    languageOptions: jsxOptions,
    plugins,
    rules: { ...SCRIPT_RULES, ...JSX_RULES, ...DIRECTIVES },
  },
  {
    files: ["**/*.{ts,tsx,mts,cts}"],
    // No `project`: the parser reads one file at a time and never resolves types or modules.
    languageOptions: { ...jsxOptions, parser: tsParser },
    plugins,
    rules: { ...SCRIPT_RULES, ...JSX_RULES, ...DIRECTIVES },
  },
  {
    // Angular inline templates (`template:` in @Component) become virtual .html files.
    files: ["**/*.ts"],
    plugins: { "@angular-eslint/template": angularTemplate },
    processor: angularTemplate.processors["extract-inline-html"],
  },
  {
    files: ["**/*.vue"],
    languageOptions: {
      parser: vueParser,
      parserOptions: { parser: tsParser, ecmaVersion: "latest", sourceType: "module", extraFileExtensions: [".vue"],
        ecmaFeatures: { jsx: true } },
    },
    plugins: { vue, "vuejs-accessibility": vueA11y, da: plugins.da },
    rules: { ...SCRIPT_RULES, ...VUE_RULES, ...DIRECTIVES },
  },
  {
    files: ["**/*.html"],
    languageOptions: { parser: angularTemplateParser },
    plugins: { "@angular-eslint/template": angularTemplate },
    rules: ANGULAR_TEMPLATE_RULES,
  },
];
