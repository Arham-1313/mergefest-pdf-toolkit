import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";

export default [
  { ignores: ["dist", "dist-demo", "compat/dist"] },
  js.configs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ["**/*.{js,jsx}"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: { ...globals.browser },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      // The classic JSX runtime (see vite.config.js) needs React in scope.
      "no-unused-vars": ["error", { varsIgnorePattern: "^React$" }],
    },
  },
  {
    files: [
      "*.config.js",
      "demo/vite.config.js",
      "compat/webpack.config.js",
      "scripts/*.js",
      "e2e/*.js",
    ],
    languageOptions: { globals: { ...globals.node } },
  },
];
