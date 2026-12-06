import { defineConfig, globalIgnores } from "eslint/config";
import next from "@next/eslint-plugin-next";
import tseslint from "typescript-eslint";
import react from "eslint-plugin-react-x";
import reactJsx from "eslint-plugin-react-jsx";
import reactDom from "eslint-plugin-react-dom";
import hooks from "eslint-plugin-react-hooks";
import importX from "eslint-plugin-import-x";
import a11y from "eslint-plugin-jsx-a11y-x";
import globals from "globals";

export default defineConfig([
  globalIgnores([".next/**", "out/**", "build/**", "coverage/**", ".codex-tmp/**", "next-env.d.ts", "vendor/braces/**"]),
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{js,mjs,jsx,ts,tsx,mts,cts}"],
    languageOptions: {
      globals: { ...globals.browser, ...globals.node },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    plugins: {
      "@next/next": next,
      "react-x": react,
      "react-jsx": reactJsx,
      "react-dom": reactDom,
      "react-hooks": hooks,
      "import-x": importX,
      "jsx-a11y-x": a11y,
    },
    rules: {
      ...next.configs["core-web-vitals"].rules,
      ...hooks.configs.recommended.rules,
      // Preserve the former Next.js preset's import and accessibility checks.
      "import-x/no-anonymous-default-export": "error",
      "jsx-a11y-x/alt-text": ["error", { elements: ["img"], img: ["Image"] }],
      "jsx-a11y-x/aria-props": "error",
      "jsx-a11y-x/aria-proptypes": "error",
      "jsx-a11y-x/aria-unsupported-elements": "error",
      "jsx-a11y-x/role-has-required-aria-props": "error",
      "jsx-a11y-x/role-supports-aria-props": "error",
      // React correctness checks; Hooks stay owned by the official React plugin.
      "react-x/no-missing-component-display-name": "error",
      "react-x/no-missing-key": "error",
      "react-x/no-duplicate-key": "error",
      "react-x/no-direct-mutation-state": "error",
      "react-x/no-component-will-mount": "error",
      "react-x/no-component-will-receive-props": "error",
      "react-x/no-component-will-update": "error",
      "react-jsx/no-children-prop": "error",
      "react-jsx/no-comment-textnodes": "error",
      "react-dom/no-dangerously-set-innerhtml-with-children": "error",
      "react-dom/no-find-dom-node": "error",
      "react-dom/no-render-return-value": "error",
      "react-dom/no-render": "error",
      "react-dom/no-hydrate": "error",
    },
  },
]);
