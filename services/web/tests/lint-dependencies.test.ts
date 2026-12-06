import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";

const webRoot = fileURLToPath(new URL("../", import.meta.url));
const require = createRequire(import.meta.url);
const nextRequire = createRequire(require.resolve("@next/eslint-plugin-next"));
const globRequire = createRequire(nextRequire.resolve("fast-glob"));
const matchRequire = createRequire(globRequire.resolve("micromatch"));
const bracesPath = matchRequire.resolve("braces");
const braces = matchRequire("braces");
const glob = nextRequire("fast-glob");
const next = require("@next/eslint-plugin-next");

function isolatedCheck(body: string) {
  const result = spawnSync(process.execPath, ["--stack-size=512", "--max-old-space-size=128", "-e", `
    const assert = require('node:assert/strict');
    const braces = require(${JSON.stringify(bracesPath)});
    const direct = name => require(require('node:path').join(${JSON.stringify(path.dirname(bracesPath))}, 'lib', name));
    const rejects = (fn, code) => assert.throws(fn, error => error instanceof RangeError && error.code === code);
    ${body}
  `], { timeout: 5000, encoding: "utf8", windowsHide: true });
  expect(result.error, result.stderr).toBeUndefined();
  expect(result.status, result.stderr).toBe(0);
}

describe("Next lint dependency maintenance patch", () => {
  it("resolves the actual Next glob chain to the maintained local package", () => {
    expect(realpathSync(bracesPath)).toBe(realpathSync(path.join(webRoot, "vendor/braces/index.js")));
    expect(matchRequire("braces/package.json").name).toBe("@aolda/braces");
  });

  it.each([
    "'{'.repeat(4900) + 'a' + '}'.repeat(4900)",
    "'('.repeat(4900) + 'a' + ')'.repeat(4900)",
    "'({'.repeat(2400) + 'a' + '})'.repeat(2400)",
    "'{'.repeat(4900) + 'a'",
    "'('.repeat(4900) + 'a'",
  ])("rejects excessive string nesting without native stack overflow: %s", expression => {
    isolatedCheck(`
      const input = ${expression};
      for (const options of [{}, {maxLength: false}, {maxLength: Infinity}]) {
        for (const name of ['parse', 'compile', 'expand', 'stringify', 'create']) {
          rejects(() => braces[name](input, options), 'ERR_BRACES_DEPTH');
        }
        rejects(() => braces(input, {...options, expand: true}), 'ERR_BRACES_DEPTH');
        rejects(() => direct('parse')(input, options), 'ERR_BRACES_DEPTH');
      }
    `);
  });

  it("bounds manually constructed ASTs and child cycles at every recursive entry", () => {
    isolatedCheck(`
      const deep = () => {
        let node = {type: 'text', value: 'a'};
        for (let i = 0; i < 3000; i++) node = {type: 'paren', nodes: [node]};
        return {type: 'root', nodes: [node]};
      };
      for (const name of ['compile', 'expand', 'stringify']) {
        for (const fn of [braces[name], direct(name)]) {
          rejects(() => fn(deep()), 'ERR_BRACES_DEPTH');
          const cycle = {type: 'root', nodes: []}; cycle.nodes.push(cycle);
          rejects(() => fn(cycle), 'ERR_BRACES_CYCLE');
          const parsed = braces.parse('{a,b}'); parsed.nodes[1].nodes.push(parsed);
          rejects(() => fn(parsed), 'ERR_BRACES_CYCLE');
        }
      }
    `);
  });

  it("rejects expand parent cycles without hanging", () => {
    isolatedCheck(`
      for (const fn of [braces.expand, direct('expand')]) {
        const ast = braces.parse('(a)');
        const paren = ast.nodes.find(node => node.type === 'paren');
        paren.parent = paren;
        rejects(() => fn(ast), 'ERR_BRACES_CYCLE');
      }
    `);
  });

  it("rejects non-parser AST representations before recursive coercion", () => {
    isolatedCheck(`
      let value = 'a'; for (let i = 0; i < 4900; i++) value = [value];
      let nodes = {type: 'text', value: 'a'};
      for (let i = 0; i < 4900; i++) nodes = {type: 'paren', nodes: new Set([nodes])};
      for (const name of ['compile', 'expand', 'stringify']) {
        for (const fn of [braces[name], direct(name)]) {
          for (const ast of [nodes, {type: 'root', nodes: [{type: 'text', value}]}]) {
            assert.throws(() => fn(ast), error => error instanceof TypeError && error.code === 'ERR_BRACES_AST');
          }
        }
      }
    `);
  });

  it("bounds inherited expansion queues and rejects queue cycles", () => {
    isolatedCheck(`
      for (const fn of [braces.expand, direct('expand')]) {
        let deep = 'a'; for (let i = 0; i < 4900; i++) deep = [deep];
        const cycle = []; cycle.push(cycle);
        for (const [queue, code] of [[deep, 'ERR_BRACES_DEPTH'], [cycle, 'ERR_BRACES_CYCLE']]) {
          const node = {type: 'paren', nodes: [{type: 'text', value: 'b'}], parent: {type: 'root', queue}};
          rejects(() => fn(node), code);
        }
        const ast = braces.parse('{a,b}');
        assert.deepEqual(fn(ast), ['a', 'b']);
        assert.deepEqual(fn(ast), ['a', 'b']);
      }
    `);
  });

  it("preserves the depth boundary and literal delimiters on a limited stack", () => {
    isolatedCheck(`
      for (const [open, close] of [['{', '}'], ['(', ')']]) {
        const input = open.repeat(128) + 'a' + close.repeat(128);
        for (const name of ['parse', 'compile', 'expand', 'stringify']) braces[name](input);
        rejects(() => braces.parse(open + input + close), 'ERR_BRACES_DEPTH');
      }
      for (const input of ['"' + '{'.repeat(300) + '"', '\\\\{'.repeat(300), '[' + '{'.repeat(300) + ']']) {
        for (const name of ['parse', 'compile', 'expand', 'stringify']) braces[name](input);
      }
    `);
  });

  it.each([
    ["{01..03}", ["01", "02", "03"]],
    ["{1..5..2}", ["1", "3", "5"]],
    ["{3..-1..2}", ["3", "1", "-1"]],
    ["{a,b}{1,2}", ["a1", "a2", "b1", "b2"]],
    ["${a,b}", ["${a,b}"]],
    ["{a", ["{a"]],
    ["({a,b}", ["(a", "(b"]],
  ])("preserves expansion of %s", (input, expected) => {
    expect(braces.expand(input)).toEqual(expected);
    expect(braces.expand(braces.parse(input))).toEqual(expected);
  });

  it("preserves options, AST subtree calls and explicit range-limit failures", () => {
    expect(braces.expand("{a,a,}", { nodupes: true, noempty: true })).toEqual(["a"]);
    expect(braces.stringify(braces.parse("{a"), { escapeInvalid: true })).toBe("{a");
    const subtree = braces.parse("{a,b}").nodes[1];
    expect(braces.compile(subtree)).toBe("(a|b)");
    expect(braces.stringify(subtree)).toBe("{a,b}");
    expect(() => braces.expand("{missing{1..100000},app}")).toThrow(/range limit/);
  });
});

describe("configured Next rootDir glob and lint diagnostics", () => {
  let fixture: string;
  beforeAll(() => {
    const temporary = path.join(webRoot, ".codex-tmp");
    mkdirSync(temporary, { recursive: true });
    fixture = mkdtempSync(path.join(temporary, "lint-dependencies-"));
    for (const name of ["apps/01", "apps/02", "apps/1", "apps/3", "apps/.hidden", "app", "app/sub", "components"]) {
      const pages = path.join(fixture, name, "pages");
      mkdirSync(pages, { recursive: true });
      // Only these roots own /about, so a changed glob cannot pass unnoticed.
      if (["apps/01", "apps/1", "apps/.hidden", "app"].includes(name)) {
        writeFileSync(path.join(pages, "about.jsx"), "export default function About() { return null; }");
      }
    }
  });
  afterAll(() => { if (fixture) rmSync(fixture, { recursive: true, force: true }); });

  it.each([
    ["apps/{01..02}", ["apps/01", "apps/02"]],
    ["apps/{1..3..2}", ["apps/1", "apps/3"]],
    ["app", ["app"]],
    ["app/**", ["app/pages", "app/sub", "app/sub/pages"]],
    ["apps/!(01|02|1|3)", ["apps/.hidden"]],
    ["{!components,components}", []],
  ])("preserves root selection for %s", (pattern, expected) => {
    expect(glob.globSync(pattern, { cwd: fixture, onlyDirectories: true }).sort()).toEqual([...expected].sort());
  });

  it.each([
    ["apps/{01..02}", 1],
    ["apps/{1..3..2}", 1],
    ["apps/!(01|02|1|3)", 1],
    ["app", 1],
    ["app/**", 0],
    [["apps/02", "apps/01"], 1],
    ["apps\\{01..02}", 1],
  ])("preserves actual no-html-link-for-pages diagnostics for %s", async (pattern, expected) => {
    const absolute = (value: string) => `${fixture.replaceAll("\\", "/")}/${value}`;
    const rootDir = typeof pattern === "string" ? absolute(pattern) : pattern.map(absolute);
    const eslint = new ESLint({
      cwd: fixture,
      overrideConfigFile: true,
      overrideConfig: [{
        files: ["**/*.jsx"],
        languageOptions: { parserOptions: { ecmaFeatures: { jsx: true } } },
        plugins: { next },
        settings: { next: { rootDir } },
        rules: { "next/no-html-link-for-pages": "error" },
      }],
    });
    const [result] = await eslint.lintText('export default function Page() { return <a href="/about">about</a>; }', { filePath: path.join(fixture, "input.jsx") });
    expect(result.fatalErrorCount).toBe(0);
    expect(result.messages.map(message => message.ruleId)).toEqual(Array(expected).fill("next/no-html-link-for-pages"));
  });

  it("fails explicitly through the real glob caller on excessive nesting", () => {
    expect(() => glob.globSync("{".repeat(4900) + "a,b" + "}".repeat(4900), { cwd: fixture, onlyDirectories: true })).toThrow(/Braces nesting exceeds/);
  });

  it("fails configured lint explicitly instead of silently dropping its roots", async () => {
    const eslint = new ESLint({
      cwd: fixture,
      overrideConfigFile: true,
      overrideConfig: [{
        plugins: { next },
        settings: { next: { rootDir: "{".repeat(4900) + "a,b" + "}".repeat(4900) } },
        rules: { "next/no-html-link-for-pages": "error" },
      }],
    });
    await expect(eslint.lintText("const value = 1;", { filePath: path.join(fixture, "input.js") })).rejects.toMatchObject({ code: "ERR_BRACES_DEPTH" });
  });
});
