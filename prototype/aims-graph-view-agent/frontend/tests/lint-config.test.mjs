import assert from "node:assert/strict";
import test from "node:test";
import { ESLint } from "eslint";

const eslint = new ESLint();
const cases = [
  ["Next.js", "@next/next/no-img-element", 'export const View = () => <img alt="example" src="/example.png" />;'],
  ["TypeScript", "@typescript-eslint/no-explicit-any", "export const value: any = 1;"],
  ["Hooks", "react-hooks/rules-of-hooks", 'import { useState } from "react"; export function View({ ready }: { ready: boolean }) { if (ready) useState(0); return null; }'],
  ["React keys", "react-x/no-missing-key", "export const View = () => [1, 2].map(value => <span>{value}</span>);"],
  ["React JSX", "react-jsx/no-children-prop", 'export const View = () => <div children="text" />;'],
  ["React DOM", "react-dom/no-dangerously-set-innerhtml-with-children", 'export const View = () => <div dangerouslySetInnerHTML={{ __html: "text" }}>child</div>;'],
  ["Imports", "import-x/no-anonymous-default-export", "export default {};"],
  ["Image alt", "jsx-a11y-x/alt-text", 'export const View = () => <img src="/example.png" />;'],
  ["ARIA names", "jsx-a11y-x/aria-props", 'export const View = () => <div aria-invalid-name="x" />;'],
  ["ARIA values", "jsx-a11y-x/aria-proptypes", 'export const View = () => <div aria-hidden="invalid" />;'],
  ["ARIA elements", "jsx-a11y-x/aria-unsupported-elements", 'export const View = () => <meta aria-label="invalid" />;'],
  ["Required ARIA", "jsx-a11y-x/role-has-required-aria-props", 'export const View = () => <div role="checkbox" />;'],
  ["Role ARIA", "jsx-a11y-x/role-supports-aria-props", 'export const View = () => <div role="button" aria-checked="true" />;'],
];

for (const [name, rule, source] of cases) {
  test(`${name} rejects a representative regression`, async () => {
    const [result] = await eslint.lintText(source, { filePath: "tests/lint-probe.tsx" });
    assert.equal(result.fatalErrorCount, 0, JSON.stringify(result.messages));
    assert.ok(result.messages.some(message => message.ruleId === rule), `${rule}: ${JSON.stringify(result.messages)}`);
  });
}

test("valid TSX has no lint diagnostics", async () => {
  const [result] = await eslint.lintText('export const View = () => <button type="button">Open</button>;', { filePath: "tests/lint-probe.tsx" });
  assert.deepEqual(result.messages, []);
});

// TypeScript owns these JSX checks after migration from eslint-plugin-react.
for (const [name, source, code] of [
  ["duplicate JSX props", 'export const View = () => <div id="a" id="b" />;', 17001],
  ["undefined JSX components", "export const View = () => <MissingComponent />;", 2304],
]) {
  test(`typecheck rejects ${name}`, async () => {
    const { default: ts } = await import("typescript");
    const { resolve } = await import("node:path");
    const file = resolve("tests/typecheck-probe.tsx");
    const config = ts.readConfigFile("tsconfig.json", ts.sys.readFile);
    const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, process.cwd());
    const options = { ...parsed.options, incremental: false, noEmit: true };
    const host = ts.createCompilerHost(options);
    const readFile = host.readFile.bind(host);
    host.readFile = path => resolve(path) === file ? source : readFile(path);
    const program = ts.createProgram([file], options, host);
    const diagnostics = ts.getPreEmitDiagnostics(program);
    assert.ok(diagnostics.some(diagnostic => diagnostic.code === code && diagnostic.file && resolve(diagnostic.file.fileName) === file), ts.formatDiagnosticsWithColorAndContext(diagnostics, {
      getCurrentDirectory: ts.sys.getCurrentDirectory,
      getCanonicalFileName: path => path,
      getNewLine: () => "\n",
    }));
  });
}
