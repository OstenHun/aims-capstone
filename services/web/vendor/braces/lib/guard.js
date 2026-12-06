'use strict';

// Hard ceiling: options.maxLength/rangeLimit must not disable traversal safety.
const MAX_NESTING = 128;

const fail = code => {
  const error = new RangeError(code === 'ERR_BRACES_CYCLE'
    ? 'Cyclic braces AST'
    : `Braces nesting exceeds the limit of ${MAX_NESTING}`);
  error.code = code;
  throw error;
};

const assertNesting = depth => {
  if (depth > MAX_NESTING) fail('ERR_BRACES_DEPTH');
};

const invalidAst = () => {
  const error = new TypeError('Expected braces AST nodes arrays and string values');
  error.code = 'ERR_BRACES_AST';
  throw error;
};

// A supplied subtree may reach a queue on a parent outside its child tree.
// expand's append/flatten recurse through these arrays as well.
const assertQueue = (queue, checked) => {
  if (queue === undefined || checked.has(queue)) return;
  if (!Array.isArray(queue)) invalidAst();
  const active = new Set();
  const stack = [{ value: queue, depth: 0, exit: false }];
  while (stack.length) {
    const { value, depth, exit } = stack.pop();
    if (!Array.isArray(value)) {
      // Range transform callbacks can leave primitive values in old queues.
      if ((value !== null && typeof value === 'object') || typeof value === 'function') invalidAst();
      continue;
    }
    if (exit) {
      active.delete(value);
      checked.add(value);
      continue;
    }
    if (active.has(value)) fail('ERR_BRACES_CYCLE');
    assertNesting(depth);
    active.add(value);
    stack.push({ value, depth, exit: true });
    for (let i = value.length - 1; i >= 0; i--) {
      stack.push({ value: value[i], depth: depth + 1, exit: false });
    }
  }
};

// expand follows parent links only until the nearest brace/root. Unclosed
// blocks legitimately retain old parents, so do not require parent identity.
const assertParents = (node, checkedQueues) => {
  const seen = new Set();
  let depth = 0;
  while (node) {
    assertQueue(node.queue, checkedQueues);
    if (node.type === 'brace' || node.type === 'root' || !node.parent) break;
    if (seen.has(node)) fail('ERR_BRACES_CYCLE');
    seen.add(node);
    if (++depth > MAX_NESTING + 1) fail('ERR_BRACES_DEPTH');
    node = node.parent;
  }
};

const assertAst = (ast, checkParents = false) => {
  const active = new Set();
  const checkedQueues = new Set();
  const stack = [{ node: ast, depth: 0, exit: false }];
  while (stack.length) {
    const { node, depth, exit } = stack.pop();
    if (!node || typeof node !== 'object') continue;
    if (exit) {
      active.delete(node);
      continue;
    }
    if (active.has(node)) fail('ERR_BRACES_CYCLE');
    // Root is depth zero; a leaf inside 128 containers is at depth 129.
    if (depth > MAX_NESTING + 1) fail('ERR_BRACES_DEPTH');
    if (node.value !== undefined && typeof node.value !== 'string') invalidAst();
    if (node.nodes !== undefined && !Array.isArray(node.nodes)) invalidAst();
    if (checkParents) assertParents(node, checkedQueues);
    if (node.nodes) {
      active.add(node);
      stack.push({ node, depth, exit: true });
      for (let i = node.nodes.length - 1; i >= 0; i--) {
        stack.push({ node: node.nodes[i], depth: depth + 1, exit: false });
      }
    }
  }
};

module.exports = { MAX_NESTING, assertNesting, assertAst };
