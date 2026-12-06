import { describe, expect, it } from "vitest";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const nextRequire = createRequire(require.resolve("@next/eslint-plugin-next"));
const globRequire = createRequire(nextRequire.resolve("fast-glob"));
const matchRequire = createRequire(globRequire.resolve("micromatch"));
const bracesPath = matchRequire.resolve("braces");

describe("PoC Next lint uses the shared braces guard", () => {
  it("resolves the real lint chain to the maintained package", () => {
    expect(matchRequire("braces/package.json").name).toBe("@aolda/braces");
  });

  it("rejects excessive nesting and cyclic ASTs on a bounded stack", () => {
    const result = spawnSync(process.execPath, ["--stack-size=512", "--max-old-space-size=128", "-e", `
      const assert = require('node:assert/strict');
      const braces = require(${JSON.stringify(bracesPath)});
      const glob = require(${JSON.stringify(nextRequire.resolve("fast-glob"))});
      const pattern = '{'.repeat(4900) + 'a,b' + '}'.repeat(4900);
      assert.throws(() => glob.globSync(pattern), {code: 'ERR_BRACES_DEPTH'});
      const ast = {type: 'root', nodes: []}; ast.nodes.push(ast);
      for (const fn of [braces.compile, braces.expand, braces.stringify]) {
        assert.throws(() => fn(ast), {code: 'ERR_BRACES_CYCLE'});
      }
      assert.deepEqual(braces.expand('{01..03}'), ['01', '02', '03']);
      assert.deepEqual(braces.expand('{a,b}{1,2}'), ['a1', 'a2', 'b1', 'b2']);
    `], { timeout: 5000, encoding: "utf8", windowsHide: true });
    expect(result.error, result.stderr).toBeUndefined();
    expect(result.status, result.stderr).toBe(0);
  });
});
