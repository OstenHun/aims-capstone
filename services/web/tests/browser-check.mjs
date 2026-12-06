import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { presentationGraph } from "../graph/presentation.ts";

const question = "선택한 항목의 근거를 알려줘.";
const python = process.env.AIMS_TEST_PYTHON ?? fileURLToPath(new URL(process.platform === "win32" ? "../../agent/.venv/Scripts/python.exe" : "../../agent/.venv/bin/python", import.meta.url));
const script = fileURLToPath(new URL("./browser_server.py", import.meta.url));
const artifacts = fileURLToPath(new URL("../artifacts/", import.meta.url));
await mkdir(artifacts, { recursive: true });
const browser = await chromium.launch({ executablePath: process.env.AIMS_TEST_CHROMIUM || undefined, headless: true });
const results = [];

async function scenario(name, check) {
  if (process.env.AIMS_BROWSER_SCENARIO && name !== process.env.AIMS_BROWSER_SCENARIO) return;
  const serverScenario = ["private_titles", "private_title_races", "private_title_pagination"].includes(name) ? "private_runs" : ["core_flow", "recommendation", "overview_selection"].includes(name) ? "normal" : name === "details_during_run" ? "model" : name;
  const key = randomBytes(32).toString("hex");
  const server = spawn(python, ["-u", script, serverScenario], { stdio: ["pipe", "pipe", "pipe"], windowsHide: true,
    env: { ...process.env, AIMS_TEST_THREAD_KEY: key } });
  let logs = "";
  server.stderr.on("data", data => { logs += data; });
  const lines = createInterface({ input: server.stdout });
  let cleaned = false;
  const ready = new Promise((resolve, reject) => {
    lines.on("line", line => { const item = JSON.parse(line); if (item.port) resolve(item.port); if (item.cleaned) cleaned = true; });
    server.on("error", reject);
    server.on("exit", code => { if (code) reject(new Error(logs)); });
  });
  const context = await browser.newContext({ viewport: { width: 1280, height: 960 }, reducedMotion: "reduce",
    httpCredentials: name.startsWith("private_") || name === "general_chat" ? { username: "aims", password: key } : undefined });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  try {
    const port = await Promise.race([ready, new Promise((_, reject) => { const timer = setTimeout(() => reject(new Error("Server startup timeout")), 10000); timer.unref(); })]);
    const base = `http://127.0.0.1:${port}`;
    await page.goto(name === "retrieval" ? `${base}/?retrieval=1` : base);
    await page.getByRole("button", { name: "질문 보내기", exact: true }).waitFor();
    await check(page, base);
    assert.deepEqual(errors, []);
    results.push(name);
    console.log(`PASS ${name}`);
  } finally {
    await context.close();
    server.stdin.write("\n");
    const exited = await Promise.race([once(server, "exit"), new Promise(resolve => { const timer = setTimeout(() => resolve(null), 8000); timer.unref(); })]);
    if (!exited) { server.kill(); throw new Error(`Server failed to stop: ${name} ${logs}`); }
    assert.equal(exited[0], 0, logs);
    assert.equal(cleaned, true, `Active work remained after ${name}`);
    lines.close();
  }
}
const submit = async page => { await page.getByRole("textbox", { name: "질문", exact: true }).fill(question); await page.getByRole("textbox", { name: "질문", exact: true }).press("Enter"); };
const state = (page, value) => page.locator(`[data-status="${value}"]`).waitFor();
const empty = async page => { assert.equal(await page.locator(".answer-part").count(), 0); assert.equal(await page.locator(".citation-list li").count(), 0); };
const graphState = async page => ({
  selection: await page.locator(".graph-selection").getAttribute("data-selection"),
  viewport: await page.locator(".viewport-readout").innerText(),
  filters: await page.locator(".graph-filters input").evaluateAll(inputs => inputs.map(input => input.checked)),
});
async function assertRestoredCamera(page, expected) {
  assert.deepEqual(await graphState(page), expected);
  const camera = await page.locator(".graph-canvas").evaluate(async el => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const cy = el._cyreg.cy, pan = cy.pan();
    return [cy.zoom().toFixed(3), pan.x.toFixed(2), pan.y.toFixed(2)].join(" · ");
  });
  assert.equal(camera, expected.viewport, "the rendered camera stays at the saved position after repaint");
}
async function explore(page) {
  await page.locator('.graph-stage[data-ready="true"]').waitFor();
  assert.ok(await page.locator(".graph-canvas canvas").count() > 0);
  const search = page.getByRole("searchbox", { name: "그래프에서 찾기" });
  await search.fill("Thanos");
  await page.getByRole("button", { name: /^Thanos/ }).click();
  assert.equal(await page.locator(".graph-selection").getAttribute("data-selection"), "technology-thanos");
  await search.fill("");
  await page.locator(".graph-filters > summary").click();
  await page.getByRole("checkbox", { name: /후보/ }).uncheck();
  await page.locator(".graph-filters > summary").click();
  await page.getByRole("button", { name: "그래프 확대", exact: true }).click();
  await page.getByRole("group", { name: "AMS 예시 지식 그래프", exact: true }).focus();
  await page.getByRole("group", { name: "AMS 예시 지식 그래프", exact: true }).press("ArrowRight");
  return graphState(page);
}

async function checkPrivateDrafts(page, base) {
  await page.getByRole("link", { name: "개인 대화" }).click();
  const btn = (name, target = page) => target.getByRole("button", { name, exact: true });
  const open = name => page.getByRole("button", { name: new RegExp("^" + name) }).click();
  const editor = page.getByLabel("질문 초안");
  async function create(title) {
    await btn("＋ 새 대화").click(); await page.getByLabel("대화 제목").fill(title);
    if (title === "멘토 시연 질문") {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.locator(".private-conversations").screenshot({ path: `${artifacts}/threads-create-${width}.png` });
      }
      await page.setViewportSize({ width: 1440, height: 1000 });
    }
    await btn("대화 만들기").click(); await editor.waitFor();
  }
  await create("멘토 시연 질문");
  await editor.fill("대화 사이를 이동해도 이 초안이 남을까요?");
  const historyWarning = page.waitForEvent("dialog", { timeout: 5000 }).then(async dialog => {
    assert.equal(dialog.type(), "beforeunload");
    await dialog.dismiss();
  });
  await Promise.all([historyWarning, page.evaluate(() => history.back())]);
  assert.equal(await editor.inputValue(), "대화 사이를 이동해도 이 초안이 남을까요?");
  await create("다음 회의");
  assert.equal(await editor.inputValue(), "");
  await editor.fill("두 번째 질문");
  await btn("☰　대화 목록").click(); await open("멘토 시연 질문");
  assert.equal(await editor.inputValue(), "대화 사이를 이동해도 이 초안이 남을까요?");
  await page.reload(); await editor.waitFor();
  assert.equal(await editor.inputValue(), "대화 사이를 이동해도 이 초안이 남을까요?");
  const firstId = new URL(page.url()).searchParams.get("thread");
  for (const dirty of [false, true]) {
    const tab = await page.context().newPage();
    await tab.goto(page.url());
    await tab.getByRole("heading", { name: "멘토 시연 질문" }).waitFor();
    await tab.getByRole("link", { name: "지식 지도", exact: true }).click();
    await btn("☰　대화 목록", tab).click();
    await tab.getByRole("button", { name: /^다음 회의/ }).click();
    await tab.getByRole("heading", { name: "다음 회의" }).waitFor();
    if (dirty) {
      const secondId = new URL(tab.url()).searchParams.get("thread");
      await tab.getByLabel("질문 초안").fill("두 번째 대화에만 남길 편집");
      const warning = tab.waitForEvent("dialog", { timeout: 5000 }).then(async dialog => {
        assert.equal(dialog.type(), "beforeunload"); await dialog.dismiss();
      });
      await Promise.all([warning, tab.evaluate(() => history.back())]);
      assert.equal(new URL(tab.url()).searchParams.get("thread"), secondId);
      assert.equal(await tab.getByLabel("질문 초안").inputValue(), "두 번째 대화에만 남길 편집");
      await btn("초안 저장", tab).click(); await tab.getByText("초안을 저장했습니다.", { exact: true }).waitFor();
      for (const [id, draft] of [[firstId, "대화 사이를 이동해도 이 초안이 남을까요?"], [secondId, "두 번째 대화에만 남길 편집"]]) {
        const stored = await tab.request.get(base + "/api/v1/conversations/" + id);
        assert.equal((await stored.json()).view_state.draft, draft);
      }
    } else {
      await tab.evaluate(() => history.back());
      await tab.getByRole("heading", { name: "멘토 시연 질문" }).waitFor({ timeout: 5000 });
      assert.equal(new URL(tab.url()).searchParams.get("thread"), firstId);
      assert.equal(await tab.getByLabel("질문 초안").inputValue(), "대화 사이를 이동해도 이 초안이 남을까요?");
      await tab.evaluate(() => history.forward());
      await tab.getByRole("heading", { name: "다음 회의" }).waitFor({ timeout: 5000 });
      assert.equal(await tab.getByLabel("질문 초안").inputValue(), "두 번째 질문");
    }
    await tab.close();
  }
  const other = await page.context().newPage();
  await other.goto(page.url()); await other.getByLabel("질문 초안").fill("다른 창에서 저장한 질문");
  await btn("초안 저장", other).click(); await other.getByText("초안을 저장했습니다.", { exact: true }).waitFor();
  await other.getByLabel("질문 초안").fill("다른 창에서 작성 중");
  await other.getByText("저장 전 초안", { exact: true }).waitFor();
  await editor.fill("이 창에 남겨 둘 질문"); await btn("초안 저장").click();
  await page.getByRole("alert").filter({ hasText: "다른 창" }).waitFor();
  assert.equal(await editor.inputValue(), "이 창에 남겨 둘 질문");
  await btn("현재 초안을 버리고 서버 버전 열기").click(); await editor.waitFor({ state: "visible" });
  await page.waitForFunction(() => document.querySelector("#question")?.value === "다른 창에서 저장한 질문");
  await other.close();
  await page.setViewportSize({ width: 1440, height: 1000 }); await page.evaluate(() => document.fonts.ready);
  await btn("← 전체 지도").click();
  await page.waitForFunction(() => !document.querySelector(".graph-canvas")._cyreg.cy.animated());
  await page.screenshot({ path: `${artifacts}/threads-desktop.png` });
  const map = page.locator(".graph-stage");
  await map.screenshot({ path: `${artifacts}/threads-overview-map.png` });
  await btn("AMS 펼치기").click(); await page.getByRole("button", { name: /기술과 선택 이유/ }).click();
  await page.waitForFunction(() => !document.querySelector(".graph-canvas")._cyreg.cy.animated());
  await map.screenshot({ path: `${artifacts}/threads-technology-map.png` });
  const branch = await map.locator(".graph-canvas").evaluate(el => {
    const cy = el._cyreg.cy, ams = cy.getElementById("project-ams");
    return { anchor: { ...ams.position() }, children: ams.outgoers('edge[type = "view"]:visible').length,
      native: cy.edges(":visible").every(edge => edge.style("curve-style") === "bezier" && !edge.segmentPoints()?.length) };
  });
  assert.deepEqual(branch, { anchor: { x: 100, y: 510 }, children: 6, native: true });
  await page.screenshot({ path: `${artifacts}/threads-technology-draft.png` });
  assert.equal(await editor.inputValue(), "다른 창에서 저장한 질문");
  await btn("☰　대화 목록").click();
  const row = page.getByRole("listitem").filter({ hasText: "멘토 시연 질문" });
  await row.getByRole("button", { name: "보관", exact: true }).click();
  await btn("보관함").click();
  await page.locator(".thread-list").getByText("멘토 시연 질문").waitFor();
  await page.locator(".private-conversations").screenshot({ path: `${artifacts}/threads-archive-desktop.png` });
  await row.getByRole("button", { name: "복원", exact: true }).click();
  await btn("대화").click();
  await page.setViewportSize({ width: 390, height: 844 });
  const panel = page.locator(".private-conversations"); await panel.scrollIntoViewIfNeeded();
  await panel.screenshot({ path: `${artifacts}/threads-list-390.png` });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await open("멘토 시연 질문"); await editor.waitFor();
  assert.equal(await editor.inputValue(), "다른 창에서 저장한 질문");
  await panel.screenshot({ path: `${artifacts}/threads-draft-390.png` });
  assert.equal(new URL(page.url()).origin, base);
  const staleId = new URL(page.url()).searchParams.get("thread");
  const archiveTab = await page.context().newPage();
  await archiveTab.goto(base + "/conversations/");
  await archiveTab.getByRole("listitem").filter({ hasText: "멘토 시연 질문" }).getByRole("button", { name: "보관" }).click();
  await archiveTab.getByText("보관함으로 옮겼습니다.").waitFor();
  await editor.fill("보관 중에는 저장할 수 없는 새 초안"); await btn("초안 저장").click();
  await page.getByRole("alert").filter({ hasText: "보관된 대화" }).waitFor();
  assert.equal(await editor.inputValue(), "보관 중에는 저장할 수 없는 새 초안");
  await btn("현재 초안을 버리고 서버 버전 열기").click();
  await page.waitForFunction(() => document.querySelector("#question")?.disabled && document.querySelector("#question").value === "다른 창에서 저장한 질문");
  await btn("☰　대화 목록").click(); await btn("보관함").click(); await row.getByRole("button", { name: "삭제" }).click();
  await btn("취소").click(); await row.getByRole("button", { name: "삭제" }).click(); await btn("삭제 확인").click();
  await page.getByText("대화를 삭제했습니다.").waitFor();
  assert.equal((await page.request.get(base + "/api/v1/conversations/" + staleId)).status(), 404);
  await archiveTab.close();
}

try {
  await scenario("private_title_races", async (page, base) => {
    const button = name => page.getByRole("button", { name, exact: true });
    const input = page.getByLabel("새 대화 제목");
    await page.getByRole("link", { name: "개인 대화" }).click();
    await button("＋ 새 대화").click(); await page.getByLabel("대화 제목", { exact: true }).fill("응답 순서 A");
    await button("대화 만들기").click(); await button("제목 편집").click();
    const id = new URL(page.url()).searchParams.get("thread");
    await input.fill("첫 저장");
    let release, received;
    const gate = new Promise(resolve => { release = resolve; });
    const arrived = new Promise(resolve => { received = resolve; });
    await page.route(url => url.pathname === "/api/v1/conversations/" + id, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      const response = await route.fetch(); received(); await gate; await route.fulfill({ response });
    }, { times: 1 });
    await button("제목 저장").click(); await arrived;
    await button("☰　대화 목록").click(); await page.getByRole("button", { name: /^첫 저장/ }).click();
    await button("제목 편집").click(); await input.fill("두 번째 저장"); await button("제목 저장").click();
    await page.getByRole("heading", { name: "두 번째 저장", exact: true }).waitFor(); release();
    await page.unrouteAll({ behavior: "wait" });
    assert.equal(await page.locator(".thread-title h2").innerText(), "두 번째 저장");
    await button("제목 편집").click(); await input.fill("실행과 동시 제목");
    let releasePatch, patchStarted, releaseRead, readStarted;
    const patchGate = new Promise(resolve => { releasePatch = resolve; });
    const patchArrived = new Promise(resolve => { patchStarted = resolve; });
    const readGate = new Promise(resolve => { releaseRead = resolve; });
    const readArrived = new Promise(resolve => { readStarted = resolve; });
    await page.route(url => url.pathname === "/api/v1/conversations/" + id, async route => {
      if (route.request().method() === "PATCH") { patchStarted(); await patchGate; return route.continue(); }
      if (route.request().method() === "GET") { const response = await route.fetch(); readStarted(); await readGate; return route.fulfill({ response }); }
      return route.continue();
    });
    await button("제목 저장").click(); await patchArrived;
    await page.getByLabel("질문 초안").fill("AMS에서 Thanos를 선택한 이유는?"); await button("질문 보내기").click(); await readArrived;
    releasePatch(); await page.getByRole("heading", { name: "실행과 동시 제목", exact: true }).waitFor();
    const remote = await (await page.request.get(base + "/api/v1/conversations/" + id)).json();
    const remotePatch = await page.request.patch(base + "/api/v1/conversations/" + id, {
      headers: { "If-Match": '"' + remote.metadata_revision + '"' }, data: { title: "이후 다른 창의 제목" },
    });
    assert.equal(remotePatch.status(), 200);
    releaseRead(); await page.unrouteAll({ behavior: "wait" }); await button("제목 편집").waitFor();
    await page.getByRole("heading", { name: "이후 다른 창의 제목", exact: true }).waitFor();
    assert.equal(await page.locator(".thread-title h2").innerText(), "이후 다른 창의 제목");
    const stored = await (await page.request.get(base + "/api/v1/conversations/" + id)).json();
    assert.equal(stored.title, "이후 다른 창의 제목");

    await button("제목 편집").click(); await input.fill("목록 응답 제목");
    let releaseListPatch, listPatchStarted, releaseList, listStarted;
    const listPatchGate = new Promise(resolve => { releaseListPatch = resolve; });
    const listPatchArrived = new Promise(resolve => { listPatchStarted = resolve; });
    const listGate = new Promise(resolve => { releaseList = resolve; });
    const listArrived = new Promise(resolve => { listStarted = resolve; });
    let heldList = false;
    let listFulfilled;
    const listFinished = new Promise(resolve => { listFulfilled = resolve; });
    await page.route(url => url.pathname === "/api/v1/conversations/" + id, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      listPatchStarted(); await listPatchGate; await route.continue();
    });
    await page.route(url => url.pathname === "/api/v1/conversations", async route => {
      if (heldList) return route.continue();
      heldList = true;
      const response = await route.fetch();
      listStarted();
      await listGate;
      await route.fulfill({ response });
      listFulfilled();
    });
    await button("제목 저장").click(); await listPatchArrived;
    const navigation = button("☰　대화 목록").click(); await listArrived;
    const listPatchResponse = page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/conversations/" + id && response.request().method() === "PATCH");
    releaseListPatch();
    const committedTitle = await listPatchResponse;
    assert.equal(committedTitle.status(), 200, await committedTitle.text());
    releaseList(); await listFinished; await navigation; await page.unrouteAll({ behavior: "wait" });
    const listRow = page.locator(".thread-list li").filter({ hasText: "목록 응답 제목" });
    await listRow.getByRole("button", { name: "보관", exact: true }).click();
    await page.getByText("보관함으로 옮겼습니다.", { exact: true }).waitFor();
    assert.deepEqual((await page.getByRole("alert").allTextContents()).filter(text => text.trim()), []);
  });
  await scenario("private_titles", async (page, base) => {
    const button = (name, target = page) => target.getByRole("button", { name, exact: true });
    const editor = page.getByLabel("질문 초안");
    const titleInput = page.getByLabel("새 대화 제목", { exact: true });
    await page.getByRole("link", { name: "개인 대화" }).click();
    async function create(title) {
      await button("＋ 새 대화").click(); await page.getByLabel("대화 제목", { exact: true }).fill(title);
      await button("대화 만들기").click(); await editor.waitFor();
    }
    await create("제목 A");
    const id = new URL(page.url()).searchParams.get("thread");
    let runs = 0, cancels = 0;
    page.on("request", request => {
      if (request.method() !== "POST") return;
      if (new URL(request.url()).pathname === "/api/v1/agent/runs") runs++;
      if (new URL(request.url()).pathname.endsWith("/cancel")) cancels++;
    });
    await editor.fill("AMS에서 Thanos를 선택한 이유는?"); await button("질문 보내기").click();
    await button("실행 취소").waitFor();
    await editor.fill("아직 보내지 않은 질문");
    await button("제목 편집").click(); await titleInput.fill("변경된 제목 A");
    let release, received;
    const gate = new Promise(resolve => { release = resolve; });
    const patchReceived = new Promise(resolve => { received = resolve; });
    await page.route(url => url.pathname === "/api/v1/conversations/" + id, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      const response = await route.fetch(); received(); await gate; await route.fulfill({ response });
    });
    await button("제목 저장").click(); await patchReceived;
    await button("☰　대화 목록").click(); await create("제목 B");
    release(); await page.unrouteAll({ behavior: "wait" });
    await page.getByRole("heading", { name: "제목 B", exact: true }).waitFor();
    await button("☰　대화 목록").click();
    await page.getByRole("button", { name: /^변경된 제목 A/ }).click();
    assert.equal(await editor.inputValue(), "아직 보내지 않은 질문");
    await page.getByText("AMS에서 Thanos를 선택한 이유는?", { exact: true }).waitFor();
    await page.reload(); await editor.waitFor();
    await page.getByRole("heading", { name: "변경된 제목 A", exact: true }).waitFor();
    const history = await (await page.request.get(base + "/api/v1/conversations/" + id)).json();
    assert.equal(history.messages.length, 1);
    const runId = history.messages[0].run_id;
    const other = await page.context().newPage(); await other.goto(page.url());
    await button("제목 편집", other).click(); await other.getByLabel("새 대화 제목").fill("다른 창의 제목");
    await button("제목 저장", other).click(); await other.getByRole("heading", { name: "다른 창의 제목", exact: true }).waitFor();
    await editor.fill("충돌 중인 질문 초안");
    await button("제목 편집").click(); await titleInput.fill("내가 편집한 제목"); await button("제목 저장").click();
    await page.getByRole("alert").filter({ hasText: "다른 창에서" }).waitFor();
    assert.equal(await titleInput.inputValue(), "내가 편집한 제목"); assert.equal(await editor.inputValue(), "충돌 중인 질문 초안");
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 1000 }); await page.locator(".private-conversations").scrollIntoViewIfNeeded();
      await page.locator(".private-conversations").screenshot({ path: `${artifacts}/private-title-conflict-${width}.png` });
    }
    await button("최신 제목 확인").click(); await page.getByRole("heading", { name: "다른 창의 제목", exact: true }).waitFor();
    assert.equal(await titleInput.inputValue(), "내가 편집한 제목"); assert.equal(await editor.inputValue(), "충돌 중인 질문 초안");
    assert.equal(await titleInput.evaluate(element => element === document.activeElement), true);
    await titleInput.evaluate(element => element.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", isComposing: true, bubbles: true, cancelable: true })));
    assert.equal(await titleInput.inputValue(), "내가 편집한 제목");
    assert.equal(await titleInput.evaluate(element => element.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true, cancelable: true }))), false);
    await titleInput.press("Enter"); await page.getByRole("heading", { name: "내가 편집한 제목", exact: true }).waitFor();
    await button("초안 저장").click(); await page.getByText("초안을 저장했습니다.", { exact: true }).waitFor();
    await button("제목 편집").click(); await titleInput.fill("버릴 제목"); await titleInput.press("Escape");
    await page.getByRole("heading", { name: "내가 편집한 제목", exact: true }).waitFor();
    await button("제목 편집").click(); await titleInput.fill("   "); assert.equal(await button("제목 저장").isDisabled(), true);
    await titleInput.fill("😀".repeat(201)); assert.equal(await button("제목 저장").isDisabled(), true);
    await titleInput.fill("😀".repeat(200)); assert.equal(await button("제목 저장").isEnabled(), true);
    await button("제목 저장").click(); await button("제목 편집").waitFor();
    await button("제목 편집").click(); await titleInput.fill("보관 전 제목"); await button("취소").click();
    await button("☰　대화 목록").click();
    const listRow = page.locator(".thread-list li").filter({ hasText: "😀".repeat(200) });
    await listRow.getByRole("button", { name: "보관", exact: true }).click(); await button("보관함").click();
    await page.getByRole("button", { name: /^😀/ }).click();
    assert.equal(await editor.isDisabled(), true);
    await button("제목 편집").click(); await titleInput.fill("보관함 제목 변경"); await titleInput.press("Enter");
    await page.getByRole("heading", { name: "보관함 제목 변경", exact: true }).waitFor();
    await page.reload(); await page.getByRole("heading", { name: "보관함 제목 변경", exact: true }).waitFor();
    const final = await (await page.request.get(base + "/api/v1/conversations/" + id)).json();
    assert.equal(final.messages[0].run_id, runId); assert.equal(final.view_state.draft, "충돌 중인 질문 초안");
    assert.equal(runs, 1); assert.equal(cancels, 0); await other.close();
  });
  await scenario("private_title_pagination", async (page, base) => {
    const button = name => page.getByRole("button", { name, exact: true });
    const endpoint = `${base}/api/v1/conversations`;
    const rows = page.locator(".thread-list .thread-open strong");
    const more = button("더 보기");
    const notice = page.getByText("대화가 바뀌어 목록을 처음부터 다시 불러왔습니다.", { exact: true });
    await page.getByRole("link", { name: "개인 대화" }).click();
    const seeded = [];
    for (let index = 0; index < 21; index++) {
      const created = await page.request.post(endpoint, { data: { title: "페이지 대화 " + index } });
      assert.equal(created.status(), 201, await created.text());
      seeded.push(await created.json());
    }
    await page.reload();
    await more.waitFor();
    assert.equal(await rows.count(), 20);
    const first = seeded[0];
    const patched = await page.request.patch(`${endpoint}/${first.thread_id}`, {
      headers: { "If-Match": '"' + first.metadata_revision + '"' }, data: { title: "다른 창에서 바꾼 제목" },
    });
    assert.equal(patched.status(), 200, await patched.text());
    const rejectedCursor = page.waitForResponse(response => new URL(response.url()).searchParams.has("cursor")
      && response.status() === 409);
    await more.click();
    assert.equal((await (await rejectedCursor).json()).code, "cursor_expired");
    await notice.waitFor({ timeout: 5000 });
    assert.equal(await rows.first().textContent(), "다른 창에서 바꾼 제목");
    assert.equal(await rows.count(), 20);
    await more.click();
    await more.waitFor({ state: "hidden" });
    assert.equal(await rows.count(), 21);
    assert.equal(new Set(await rows.allTextContents()).size, 21);

    await page.getByRole("button", { name: /^다른 창에서 바꾼 제목/ }).click();
    await button("제목 편집").click();
    await page.getByLabel("새 대화 제목").fill("더 보기 도중 저장한 제목");
    const write = Promise.withResolvers();
    const writeStarted = Promise.withResolvers();
    const pageRead = Promise.withResolvers();
    const releasePage = Promise.withResolvers();
    async function waitForPhase(signal, message) {
      let timeout;
      try {
        return await Promise.race([signal, new Promise((_, reject) => {
          timeout = setTimeout(() => reject(new Error(message)), 5000);
        })]);
      } finally {
        clearTimeout(timeout);
      }
    }
    await page.route(url => url.pathname === "/api/v1/conversations/" + first.thread_id, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      writeStarted.resolve();
      await write.promise;
      return route.continue();
    });
    await page.route(url => url.pathname === "/api/v1/conversations" && url.searchParams.has("cursor"), async route => {
      let response;
      try {
        response = await route.fetch({ timeout: 5000 });
      } catch (error) {
        pageRead.resolve(error);
        await route.abort().catch(() => {});
        return;
      }
      pageRead.resolve(response);
      await releasePage.promise;
      await route.fulfill({ response });
    });
    try {
      await button("제목 저장").click();
      await waitForPhase(writeStarted.promise, "Title PATCH did not start");
      await button("☰　대화 목록").click();
      await more.click();
      const previousPage = await waitForPhase(pageRead.promise, "Cursor request did not return its original page");
      if (previousPage instanceof Error) throw previousPage;
      assert.ok(previousPage.ok());
      const stored = page.waitForResponse(response => response.url() === `${endpoint}/${first.thread_id}` && response.request().method() === "PATCH");
      write.resolve();
      assert.equal((await stored).status(), 200);
      await page.getByRole("button", { name: /^더 보기 도중 저장한 제목/ }).waitFor();
      releasePage.resolve();
      await notice.waitFor({ timeout: 5000 });
      assert.equal(await rows.first().textContent(), "더 보기 도중 저장한 제목");
      assert.equal(await rows.count(), 20);
    } finally {
      write.resolve();
      releasePage.resolve();
      await page.unrouteAll({ behavior: "wait" });
    }
    await more.click();
    await more.waitFor({ state: "hidden" });
    assert.equal(new Set(await rows.allTextContents()).size, 21);
    assert.deepEqual((await page.getByRole("alert").allTextContents()).filter(text => text.trim()), []);

    const lastTitle = await rows.last().textContent();
    await page.getByRole("button", { name: new RegExp("^" + lastTitle + " ") }).click();
    await page.getByRole("heading", { name: lastTitle, exact: true }).waitFor();
    const lastId = new URL(page.url()).searchParams.get("thread");
    const holdRename = Promise.withResolvers();
    const renameStarted = Promise.withResolvers();
    await page.route(url => url.pathname === "/api/v1/conversations/" + lastId, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      renameStarted.resolve();
      await holdRename.promise;
      await route.continue();
    });
    try {
      await button("제목 편집").click();
      await page.getByLabel("새 대화 제목").fill("둘째 페이지에서 변경한 제목");
      await button("제목 저장").click();
      await waitForPhase(renameStarted.promise, "Late title PATCH did not start");
      await button("☰　대화 목록").click();
      await more.waitFor();
      assert.equal(await rows.count(), 20);
      assert.ok(!(await rows.allTextContents()).includes(lastTitle));
      holdRename.resolve();
      await rows.first().filter({ hasText: "둘째 페이지에서 변경한 제목" }).waitFor();
      assert.equal(await rows.count(), 20);
    } finally {
      holdRename.resolve();
      await page.unrouteAll({ behavior: "wait" });
    }

    await page.getByRole("button", { name: /^둘째 페이지에서 변경한 제목/ }).click();
    const denyRename = Promise.withResolvers(), deniedStarted = Promise.withResolvers();
    const holdList = Promise.withResolvers(), listFetched = Promise.withResolvers();
    await page.route(url => url.pathname === "/api/v1/conversations/" + lastId, async route => {
      if (route.request().method() !== "PATCH") return route.continue();
      deniedStarted.resolve();
      await denyRename.promise;
      await route.fulfill({ status: 401 });
    });
    await page.route(url => url.pathname === "/api/v1/conversations", async route => {
      const response = await route.fetch({ timeout: 5000 }).catch(error => error);
      listFetched.resolve(response);
      await holdList.promise;
      if (response instanceof Error) await route.abort();
      else await route.fulfill({ response });
    });
    try {
      await button("제목 편집").click();
      await page.getByLabel("새 대화 제목").fill("권한이 회수된 제목");
      await button("제목 저장").click();
      await waitForPhase(deniedStarted.promise, "Title denial request did not start");
      await button("☰　대화 목록").click();
      const previousList = await waitForPhase(listFetched.promise, "List was not read before title denial");
      if (previousList instanceof Error) throw previousList;
      assert.ok(previousList.ok());
      denyRename.resolve();
      await page.getByRole("alert").filter({ hasText: "접근할 수 없는 대화" }).waitFor();
      holdList.resolve();
      await page.locator(".private-conversations[aria-busy=false]").waitFor();
      assert.equal(await rows.count(), 0);
    } finally {
      denyRename.resolve();
      holdList.resolve();
      await page.unrouteAll({ behavior: "wait" });
    }

    for (const denial of ["rename_401", "rename_404", "list_401"]) {
      const archivedTitle = "삭제 확인 대화 " + denial;
      const created = await (await page.request.post(endpoint, { data: { title: archivedTitle } })).json();
      const archivedResponse = await page.request.patch(`${endpoint}/${created.thread_id}`, {
        headers: { "If-Match": '"' + created.metadata_revision + '"' }, data: { status: "archived" },
      });
      assert.ok(archivedResponse.ok());
      const archived = await archivedResponse.json();
      const editing = denial === "rename_404" ? archived
        : await (await page.request.post(endpoint, { data: { title: "다른 편집 대화 " + denial } })).json();
      await page.reload();
      if (denial === "rename_404") await button("보관함").click();
      await page.getByRole("button", { name: new RegExp("^" + editing.title + " ") }).click();
      await page.getByRole("heading", { name: editing.title, exact: true }).waitFor();
      const held = Promise.withResolvers(), started = Promise.withResolvers();
      await page.route(url => url.pathname === "/api/v1/conversations/" + editing.thread_id, async route => {
        if (route.request().method() !== "PATCH") return route.continue();
        started.resolve();
        await held.promise;
        if (denial === "rename_401") await route.fulfill({ status: 401 });
        else await route.continue();
      });
      try {
        await button("제목 편집").click();
        await page.getByLabel("새 대화 제목").fill("접근 오류가 발생한 제목");
        await button("제목 저장").click();
        await waitForPhase(started.promise, "Rename did not start before opening delete confirmation");
        await button("☰　대화 목록").click();
        await button("보관함").click();
        const archivedRow = page.locator(".thread-list li").filter({ hasText: archivedTitle });
        await archivedRow.getByRole("button", { name: "삭제", exact: true }).click();
        const confirmation = page.getByRole("group", { name: "대화 삭제 확인" });
        assert.match(await confirmation.innerText(), new RegExp(archivedTitle));
        if (denial === "rename_404") {
          const removed = await page.request.delete(`${endpoint}/${archived.thread_id}`, {
            headers: { "If-Match": '"' + archived.metadata_revision + '"' },
          });
          assert.equal(removed.status(), 204);
        }
        if (denial === "list_401") {
          await page.route(url => url.pathname === "/api/v1/conversations" && url.searchParams.get("status") === "archived",
            route => route.fulfill({ status: 401 }), { times: 1 });
        }
        held.resolve();
        await confirmation.waitFor({ state: "hidden" });
        assert.equal(await archivedRow.count(), 0);
      } finally {
        held.resolve();
        await page.unrouteAll({ behavior: "wait" });
      }
    }
  });
  await scenario("private_runs", async page => {
    const ask = "AMS에서 Thanos를 선택한 이유는?";
    const runsPath = "/api/v1/agent/runs";
    const cancelRoute = `**${runsPath}/*/cancel`;
    let submissions = 0;
    page.on("request", request => {
      if (request.method() === "POST" && new URL(request.url()).pathname === runsPath) submissions++;
    });
    await page.getByRole("link", { name: "개인 대화" }).click();
    const button = name => page.getByRole("button", { name, exact: true });
    async function create(title) {
      await button("＋ 새 대화").click();
      await page.getByLabel("대화 제목").fill(title);
      await button("대화 만들기").click();
      await page.getByRole("heading", { name: title, exact: true }).waitFor();
    }
    await create("저장 확인 A");
    const editor = page.getByLabel("질문 초안");
    async function sendQuestion() {
      await editor.fill(ask);
      await button("질문 보내기").click();
    }
    async function interruptStatusRead() {
      const release = Promise.withResolvers();
      let armed = false;
      let interrupted = false;
      await page.route(`**${runsPath}/*`, async route => {
        if (armed && !interrupted) {
          interrupted = true;
          return route.abort();
        }
        if (interrupted) await release.promise;
        return route.continue();
      });
      return {
        arm() { armed = true; },
        retrying: () => page.waitForRequest(request =>
          interrupted && request.method() === "GET" && new URL(request.url()).pathname.startsWith(runsPath + "/")),
        resume: release.resolve,
        async restore() {
          release.resolve();
          await page.unrouteAll({ behavior: "wait" });
        },
      };
    }
    await sendQuestion();
    await button("실행 취소").waitFor();
    await editor.fill("다음에 확인할 질문");
    await create("저장 확인 B");
    assert.equal(await page.locator(".saved-exchange").count(), 0);
    await button("☰　대화 목록").click();
    await page.getByRole("button", { name: /^저장 확인 A/ }).click();
    const answer = page.locator(".saved-exchange .answer-part");
    await answer.first().waitFor();
    assert.match(await answer.first().innerText(), /Thanos/);
    await page.reload();
    await answer.first().waitFor();
    assert.equal(await editor.inputValue(), "다음에 확인할 질문");
    assert.equal(submissions, 1);
    await page.getByRole("button", { name: /^답변 인용 1: synthetic-evidence-retention/ }).click();
    assert.equal(await page.locator(".graph-selection").getAttribute("data-selection"), "technology-thanos");
    await page.getByText("5개 노드 · 4개 관계", { exact: false }).waitFor();
    await button("인용 전 탐색으로 돌아가기").click();
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await page.evaluate(() => document.fonts.ready);
      await page.locator(".private-conversations").scrollIntoViewIfNeeded();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      await page.screenshot({ path: artifacts + "/private-runs-" + width + ".png" });
      await page.locator(".private-conversations").screenshot({ path: artifacts + "/private-runs-panel-" + width + ".png" });
    }
    const acceptedCancellation = await interruptStatusRead();
    await page.route(cancelRoute, route => {
      acceptedCancellation.arm();
      return route.continue();
    }, { times: 1 });
    try {
      await sendQuestion();
      const acknowledgement = page.waitForResponse(cancelRoute);
      const retrying = acceptedCancellation.retrying();
      await button("실행 취소").click();
      assert.equal((await (await acknowledgement).json()).state, "cancel_requested");
      await retrying;
      await page.getByRole("status").filter({ hasText: "취소를 확인하고 있습니다." }).waitFor();
    } finally {
      await acceptedCancellation.restore();
    }
    await page.getByText("실행을 취소했습니다.", { exact: true }).waitFor();
    await page.reload();
    await page.getByText("실행을 취소했습니다.", { exact: true }).waitFor();
    assert.equal(await page.locator(".saved-exchange").count(), 2);
    assert.equal(submissions, 2);
    // Lose the first response that would refresh the editor after a successful admission.
    const thread = new URL(page.url()).searchParams.get("thread");
    await page.route(url => url.pathname.endsWith("/conversations/" + thread), route => route.abort(), { times: 1 });
    await sendQuestion();
    await page.getByRole("alert").filter({ hasText: "질문은 접수했습니다" }).waitFor();
    await page.reload();
    await page.waitForFunction(() => document.querySelectorAll(".saved-exchange .answer-part").length === 2);
    assert.equal(await editor.inputValue(), "");
    assert.equal(await page.locator(".saved-exchange").count(), 3);
    assert.equal(submissions, 3);
    // Recover in the same component, then intentionally ask the same question again.
    await page.route(url => url.pathname.endsWith("/conversations/" + thread), route => route.abort(), { times: 1 });
    await sendQuestion();
    await page.getByRole("alert").filter({ hasText: "질문은 접수했습니다" }).waitFor();
    await button("현재 초안을 버리고 서버 버전 열기").click();
    await page.waitForFunction(() => document.querySelectorAll(".saved-exchange .answer-part").length === 3);
    await sendQuestion();
    await page.waitForFunction(() => document.querySelectorAll(".saved-exchange .answer-part").length === 4);
    assert.equal(await page.locator(".saved-exchange").count(), 5);
    assert.equal(submissions, 5);
    await page.locator(".saved-citations summary").first().click();
    await page.locator(".saved-citations[open]").first().screenshot({ path: artifacts + "/private-runs-range-390.png" });

    // Deliver the cancellation after the same run has already completed on the server.
    const exchanges = page.locator(".saved-exchange");
    const nextExchange = await exchanges.count();
    const releaseCancel = Promise.withResolvers();
    await page.route(cancelRoute, async route => {
      await releaseCancel.promise;
      await route.continue();
    }, { times: 1 });
    try {
      await sendQuestion();
      const cancelling = page.waitForRequest(cancelRoute);
      await button("실행 취소").click();
      const cancelUrl = (await cancelling).url();
      const exchange = exchanges.nth(nextExchange);
      await exchange.locator(".answer-part").waitFor();
      await exchange.locator(".saved-citations summary").waitFor();
      const cancelled = page.waitForResponse(response => response.url() === cancelUrl);
      releaseCancel.resolve();
      assert.equal((await (await cancelled).json()).state, "already_terminal");
      await page.locator("#question:enabled").waitFor();
      assert.equal(await page.getByRole("status").filter({ hasText: /취소/ }).count(), 0);
    } finally {
      releaseCancel.resolve();
      await page.unrouteAll({ behavior: "wait" });
    }

    // Lose both the cancellation and the first status read after it.
    const unconfirmedCancellation = await interruptStatusRead();
    await page.route(cancelRoute, route => {
      unconfirmedCancellation.arm();
      return route.abort();
    }, { times: 1 });
    try {
      await sendQuestion();
      const retrying = unconfirmedCancellation.retrying();
      await button("실행 취소").click();
      await retrying;
      const cancellationNotice = page.getByText("취소 요청을 확인하지 못했습니다.", { exact: false });
      await cancellationNotice.waitFor();
      await editor.fill("다음 질문 초안");
      unconfirmedCancellation.resume();
      await exchanges.nth(nextExchange + 1).locator(".answer-part").waitFor();
      await cancellationNotice.waitFor({ state: "hidden" });
      assert.equal(await editor.inputValue(), "다음 질문 초안");
    } finally {
      await unconfirmedCancellation.restore();
    }
  });
  await scenario("private_drafts", checkPrivateDrafts);
  await scenario("general_chat", async page => {
    const conversations = page.getByRole("link", { name: "개인 대화" });
    await conversations.waitFor();
    await page.route("**/experimental/graph?*", route => route.fulfill({ status: 503 }));
    await page.route("**/healthz", async route => {
      const response = await route.fetch();
      const status = await response.json();
      await route.fulfill({ response, json: { ...status, conversation_answer_mode: "example_citations" } });
    }, { times: 1 });
    await conversations.click();
    await page.getByRole("alert").filter({ hasText: "공유 자료를 불러오지 못했습니다." }).waitFor();
    await page.getByRole("button", { name: "＋ 새 대화" }).click();
    await page.getByLabel("대화 제목").fill("일반 대화 확인");
    await page.getByRole("button", { name: "대화 만들기" }).click();
    const editor = page.getByLabel("질문 초안");
    const send = page.getByRole("button", { name: "질문 보내기", exact: true });
    const prompt = "파란 고래를 한 문장으로 설명해 줘.";
    await editor.fill(prompt);
    await send.click();
    await page.getByRole("alert").filter({ hasText: "답변 방식이 바뀌었습니다." }).waitFor();
    await page.getByText(/일반 대화입니다/).waitFor();
    assert.equal(await editor.inputValue(), prompt);
    assert.equal(await page.locator(".saved-exchange").count(), 0);
    const threadId = new URL(page.url()).searchParams.get("thread");
    const thread = await page.request.get(new URL("/api/v1/conversations/" + threadId, page.url()).href);
    assert.equal((await thread.json()).view_state.draft, prompt);
    await send.click();
    await page.getByText(`모의 일반 답변: ${prompt}`, { exact: true }).waitFor();
    await page.reload();
    const saved = page.getByRole("article", { name: "저장된 문답" });
    await saved.getByText("일반 답변", { exact: true }).waitFor();
    assert.equal(await saved.locator(".saved-citations, .part-references").count(), 0);
    assert.equal(await saved.locator(".answer-part").innerText(), `모의 일반 답변: ${prompt}`);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.locator(".private-conversations").screenshot({ path: `${artifacts}/general-chat-${width}.png` });
    }
    await page.route("**/healthz", async route => {
      const response = await route.fetch();
      const status = await response.json();
      await route.fulfill({ response, json: { ...status, conversation_answer_mode: null } });
    }, { times: 1 });
    await page.reload();
    const retry = page.getByRole("button", { name: "답변 방식 다시 확인" });
    await retry.waitFor();
    await editor.fill("서버 전환 중 작성한 초안");
    await page.route("**/healthz", async route => {
      const response = await route.fetch();
      const { status, protocol_version } = await response.json();
      await route.fulfill({ response, json: { status, protocol_version } });
    }, { times: 1 });
    await retry.click();
    await page.getByRole("heading", { name: "현재 서버에서 개인 대화를 열 수 없습니다" }).waitFor();
    assert.equal(await editor.inputValue(), "서버 전환 중 작성한 초안");
    assert.equal(await page.getByRole("button", { name: "초안 저장" }).count(), 0);
    assert.equal(await send.count(), 0);
  });
  await scenario("recommendation", async (page, base) => {
    const input = page.getByRole("textbox", { name: "질문", exact: true });
    const map = page.locator(".graph-stage");
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.setViewportSize({ width: 1600, height: 1000 });
    await page.evaluate(() => document.fonts.ready);
    const font = await page.locator("#question").evaluate(el => ({ family: getComputedStyle(el).fontFamily, size: getComputedStyle(el).fontSize, line: getComputedStyle(el).lineHeight }));
    assert.match(font.family, /Noto Sans KR Variable/); assert.equal(font.size, "14px"); assert.equal(font.line, "22px");
    assert.equal(await page.evaluate(() => [...document.fonts].some(font => font.family.includes("Noto Sans KR Variable") && font.status === "loaded")), true);
    await page.screenshot({ path: `${artifacts}/recommendation-overview-1600.png` });
    await input.fill("작성 중 질문");
    await page.getByRole("button", { name: "AMS 펼치기", exact: true }).press("Enter");
    assert.equal(await page.locator(".facet-list button").count(), 6);
    await page.getByRole("button", { name: /배경과 목표/ }).click();
    assert.match(await page.locator(".scope-notice").innerText(), /아직 연결하지/);
    assert.equal(await page.locator(".question-context").getAttribute("data-context"), "");
    await page.getByRole("button", { name: /기술과 선택 이유/ }).click();
    assert.equal(await map.getAttribute("data-map-stage"), "technology");
    assert.equal(await input.inputValue(), "작성 중 질문");
    await page.screenshot({ path: `${artifacts}/recommendation-technology-1600.png` });
    const search = page.getByRole("searchbox", { name: "그래프에서 찾기" });
    await search.fill("Thanos"); await page.getByRole("button", { name: /^Thanos/ }).click(); await search.fill("");
    const hoverPoint = await page.locator(".graph-canvas").evaluate(el => ({ ...el._cyreg.cy.getElementById("rationale-long-term-retention").renderedPosition() }));
    await page.locator(".graph-canvas").hover({ position: hoverPoint });
    await page.locator(".node-preview").waitFor();
    assert.equal(await page.locator(".graph-selection").getAttribute("data-selection"), "technology-thanos");
    await page.getByRole("button", { name: "답변", exact: true }).click();
    const started = page.waitForRequest(request => request.url().endsWith("/experimental/agent/runs") && request.method() === "POST");
    await input.fill("AMS에서 Thanos를 선택한 이유는?"); await input.press("Enter");
    const body = (await started).postDataJSON(); assert.equal(body.graph_context.id, "technology-thanos");
    await state(page, "completed");
    assert.equal(await page.locator('[data-runtime="assistant-ui"] .answer-part').count(), 1);
    const answer = await page.locator(".answer-part").textContent();
    await input.fill("비교 기록도 있어?");
    const before = await graphState(page);
    await page.getByRole("button", { name: /^답변 인용 1:/ }).click();
    assert.match(await page.locator(".record-details").innerText(), /E1 · synthetic-evidence-retention/);
    assert.match(await page.locator(".detail-limit").innerText(), /원문 제목·발췌·URL은 미연결/);
    assert.equal(await page.getByRole("button", { name: "원문 미연결", exact: true }).isDisabled(), true);
    for (const [width, height] of [[1600, 1000], [1440, 960], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.locator(".conversation").scrollIntoViewIfNeeded();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      for (const [selector, size, line] of [
        [".detail-question > p:not(.detail-relation)", "14px", "22px"],
        [".detail-limit", "13px", "20px"], [".detail-label", "13px", "20px"],
        [".detail-question small", "13px", "20px"], [".detail-relation", "13px", "20px"],
      ]) {
        const style = await page.locator(selector).first().evaluate(el => ({ size: getComputedStyle(el).fontSize, line: getComputedStyle(el).lineHeight }));
        assert.deepEqual(style, { size, line }, `${selector} at ${width}px`);
      }
      await page.locator(".panel-scroll").evaluate(el => { el.scrollTop = 0; });
      await page.screenshot({ path: `${artifacts}/recommendation-evidence-${width}.png` });
      await page.locator(".panel-scroll").evaluate(el => { el.scrollTop = el.scrollHeight; });
      await page.screenshot({ path: `${artifacts}/recommendation-evidence-bottom-${width}.png` });
      await page.getByRole("button", { name: "대화로 돌아가기", exact: true }).click();
      assert.equal(await input.inputValue(), "비교 기록도 있어?"); assert.equal(await page.locator(".answer-part").textContent(), answer);
      await page.locator(".panel-scroll").evaluate(el => { el.scrollTop = 0; });
      await page.screenshot({ path: `${artifacts}/recommendation-answer-${width}.png` });
      await page.getByRole("button", { name: /^답변 인용 1:/ }).click();
    }
    await page.setViewportSize({ width: 1600, height: 1000 });
    await page.getByRole("button", { name: "인용 전 탐색으로 돌아가기", exact: true }).click();
    await assertRestoredCamera(page, before); assert.equal(await map.getAttribute("data-map-stage"), "technology");
    assert.equal(await input.inputValue(), "비교 기록도 있어?");
    await page.getByRole("button", { name: "대화로 돌아가기", exact: true }).click();
    await page.getByRole("button", { name: "← 전체 지도", exact: true }).click();
    assert.equal(await map.getAttribute("data-map-stage"), "overview"); assert.equal(await input.inputValue(), "비교 기록도 있어?");
    assert.equal(await page.locator(".answer-part").textContent(), answer);
    // Composition Enter never submits; Shift+Enter remains a native newline.
    await input.dispatchEvent("keydown", { key: "Enter", isComposing: true, bubbles: true });
    assert.equal(await page.locator(".answer-part").textContent(), answer);
    await input.press("Shift+Enter"); assert.match(await input.inputValue(), /\n/);
    await page.getByRole("button", { name: "새 질문", exact: true }).click();
    await input.fill(" "); assert.equal(await page.getByRole("button", { name: "질문 보내기", exact: true }).isDisabled(), true);
    await input.fill("가".repeat(1001)); assert.equal(await page.getByRole("button", { name: "질문 보내기", exact: true }).isDisabled(), true);
    const snapshot = await (await page.request.get(`${base}/experimental/graph?thread_id=synthetic-thread`)).json();
    assert.equal(snapshot.nodes.some(node => node.id.startsWith("view:")), false);
    console.log(JSON.stringify({ recommendationFont: font, widths: [1600, 1440, 390], reducedMotion: await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches) }));
  });
  await scenario("overview_selection", async page => {
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.setViewportSize({ width: 1600, height: 1000 });
    const input = page.locator("#question");
    const search = page.getByRole("searchbox", { name: "그래프에서 찾기" });
    await input.fill("관계를 보며 쓰던 질문");
    for (const reducedMotion of ["reduce", "no-preference"]) {
      await page.emulateMedia({ reducedMotion });
      for (const stage of ["overview", "technology"]) {
        for (const [query, id, nodes] of [
          ["선택 기술", "decision-thanos", ["decision-metrics-retention", "technology-thanos"]],
          ["Thanos", "technology-thanos", ["technology-thanos"]],
        ]) {
          if (stage === "technology") {
            await page.getByRole("button", { name: "AMS 펼치기", exact: true }).click();
            await page.getByRole("button", { name: /기술과 선택 이유/ }).click();
          }
          await search.fill(query);
          await page.locator(".result-item").filter({ hasText: query }).first().click();
          await search.fill("");
          await page.getByRole("button", { name: "선택 확대", exact: true }).click();
          await page.getByRole("button", { name: "← 전체 지도", exact: true }).click();
          await page.waitForFunction(() => !document.querySelector(".graph-canvas")._cyreg.cy.animated());
          const overview = await page.locator(".graph-canvas").evaluate((el, ids) => {
            const cy = el._cyreg.cy;
            return { visible: ids.every(id => cy.getElementById(id).visible()), bounds: cy.elements(":visible").renderedBoundingBox(), width: cy.width(), height: cy.height() };
          }, [id, ...nodes]);
          assert.equal(overview.visible, true, `${id}: ${stage}, ${reducedMotion}`);
          if (nodes.length === 2) {
            assert.equal(await page.locator(".graph-canvas").evaluate((el, ids) =>
              ids.every(node => el._cyreg.cy.getElementById(node).hasClass("related")), nodes), true);
          }
          assert.ok(overview.bounds.x1 >= 0 && overview.bounds.y1 >= 0 && overview.bounds.x2 <= overview.width && overview.bounds.y2 <= overview.height, "Fit uses the updated visible elements");
          await page.getByRole("button", { name: "선택 확대", exact: true }).click();
          await page.waitForFunction(() => !document.querySelector(".graph-canvas")._cyreg.cy.animated());
          assert.equal(await page.locator(".graph-canvas").evaluate(el => el._cyreg.cy.zoom()), 1.15);
          assert.equal(await page.locator(".graph-selection").getAttribute("data-selection"), id);
          assert.equal(await page.locator(".question-context").getAttribute("data-context"), id);
          assert.equal(await input.inputValue(), "관계를 보며 쓰던 질문");
        }
      }
    }
    await page.screenshot({ path: `${artifacts}/overview-selection-restored.png` });
  });
  await scenario("details_during_run", async page => {
    await explore(page);
    let cancellations = 0;
    page.on("request", request => { if (request.url().endsWith("/cancel")) cancellations++; });
    await submit(page);
    await page.getByRole("button", { name: "전체 취소", exact: true }).waitFor();
    await page.locator("#question").fill("생성 중 쓰는 다음 질문");
    await page.getByRole("button", { name: "상세", exact: true }).click();
    await page.getByRole("button", { name: "대화로 돌아가기", exact: true }).click();
    await state(page, "completed");
    assert.equal(cancellations, 0); assert.equal(await page.locator("#question").inputValue(), "생성 중 쓰는 다음 질문");
    assert.equal(await page.locator(".answer-part").count(), 1);
  });
  await scenario("long_answer", async page => {
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.locator("#question").fill("AMS에서 Thanos를 선택한 이유는?"); await page.locator("#question").press("Enter");
    await state(page, "completed");
    assert.ok((await page.locator(".answer-part").textContent()).length > 1300);
    await page.locator("#question").fill("긴 답변을 읽으며 쓰는 초안");
    for (const [width, height] of [[1600, 1000], [1440, 960], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.locator(".conversation").scrollIntoViewIfNeeded();
      const scroll = page.locator(".panel-scroll");
      assert.equal(await scroll.evaluate(el => el.scrollHeight > el.clientHeight), true);
      await scroll.evaluate(el => { el.scrollTop = 0; });
      await page.screenshot({ path: `${artifacts}/recommendation-long-top-${width}.png` });
      await scroll.evaluate(el => { el.scrollTop = el.scrollHeight; });
      await page.screenshot({ path: `${artifacts}/recommendation-long-bottom-${width}.png` });
      assert.equal(await page.locator("#question").inputValue(), "긴 답변을 읽으며 쓰는 초안");
      assert.equal(await page.getByRole("button", { name: /synthetic-evidence-retention.*그래프에서 근거 확인/ }).isVisible(), true);
    }
  });
  await scenario("refresh", async page => {
    await explore(page);
    const cancellations = [];
    page.on("response", response => { if (response.url().endsWith("/cancel")) cancellations.push(response.status()); });
    const started = page.waitForResponse(response => response.url().endsWith("/experimental/agent/runs"));
    await submit(page); await started;
    const cancelled = page.waitForResponse(response => response.url().endsWith("/cancel"));
    await page.getByRole("button", { name: "자료 새로고침", exact: true }).click();
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await cancelled;
    await empty(page);
    assert.equal(await page.locator(".question-context").getAttribute("data-context"), "");
    assert.equal(await page.locator(".question-bubble").count(), 0);
    assert.equal(await page.locator('[data-status="idle"]').count(), 1);
    assert.ok(cancellations.length > 0);
    // A new run works after the old one was disposed, with genuine server results.
    await explore(page); await submit(page); await state(page, "completed");
    assert.equal(await page.locator(".answer-part").count(), 1);
    await page.screenshot({ path: `${artifacts}/refresh-completed.png`, fullPage: true });
  });
  await scenario("stale_graph", async page => {
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.getByRole("textbox", { name: "질문", exact: true }).fill("AMS에서 Thanos를 선택한 이유는?");
    await page.getByRole("button", { name: "질문 보내기", exact: true }).click();
    await state(page, "error"); await empty(page);
    assert.equal(await page.locator(".graph-canvas").count(), 0);
    assert.equal(await page.getByRole("button", { name: "자료 다시 불러오기", exact: true }).isVisible(), true);
    await page.screenshot({ path: `${artifacts}/stale-graph-rejected.png`, fullPage: true });
  });
  for (const [name, message] of [["conflict", "충돌"], ["incomplete", "일부만"]]) await scenario(name, async page => {
    const explored = await explore(page); await submit(page); await state(page, "abstained"); await empty(page);
    assert.match(await page.locator('[data-status="abstained"]').innerText(), new RegExp(message));
    assert.deepEqual(await graphState(page), explored);
  });
  await scenario("normal", async (page, base) => {
    assert.equal(await page.getByRole("button", { name: "질문 보내기", exact: true }).isDisabled(), true);
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.screenshot({ path: `${artifacts}/empty-desktop.png`, fullPage: true });
    // Click the rendered AMS node using the current camera and presentation coordinates.
    const [zoom, x, y] = (await page.locator(".viewport-readout").innerText()).split(" · ").map(Number);
    const snapshot = await (await page.request.get(`${base}/experimental/graph?thread_id=synthetic-thread`)).json();
    const ams = presentationGraph(snapshot).nodes.find(node => node.id === "project-ams");
    await page.locator(".graph-canvas").click({ position: { x: x + ams.x * 1.5 * zoom, y: y + ams.y * zoom } });
    assert.equal(await page.locator(".graph-selection").getAttribute("data-selection"), "project-ams");
    const explored = await explore(page);
    await page.getByRole("button", { name: "탐색 저장", exact: true }).click();
    await page.getByRole("button", { name: "선택 확대", exact: true }).click();
    assert.notEqual((await graphState(page)).viewport, explored.viewport);
    await page.getByRole("button", { name: "선택 해제", exact: true }).click();
    await page.locator(".graph-filters > summary").click();
    await page.getByRole("button", { name: "모두 해제", exact: true }).click();
    await page.locator(".graph-filters > summary").click();
    await page.getByRole("button", { name: "이전 탐색", exact: true }).click();
    await assertRestoredCamera(page, explored);
    await page.getByRole("button", { name: "밝은 화면", exact: true }).click();
    assert.deepEqual(await graphState(page), explored);
    await page.screenshot({ path: `${artifacts}/graph-light.png`, fullPage: true });
    await page.getByRole("button", { name: "밝은 화면", exact: true }).click();
    await page.getByRole("button", { name: "답변", exact: true }).click();
    await page.getByRole("button", { name: question, exact: true }).click();
    await page.getByRole("textbox", { name: "질문", exact: true }).press("Enter");
    await state(page, "completed");
    assert.deepEqual(await graphState(page), explored, "graph.noop and the answer must preserve exploration");
    assert.match(await page.locator(".answer-part").innerText(), /Thanos를 장기 저장 기술로 선택/);
    const references = await page.locator(".citation-list").innerText();
    for (const text of ["synthetic-evidence-retention", "synthetic-source-ams", "synthetic-revision-1", "synthetic-block-retention"]) assert.ok(references.includes(text));
    assert.equal(await page.locator(".references a").count(), 0);
    assert.equal(await page.locator('[role="status"]').evaluate(el => el === document.activeElement), true);
    const graphBounds = await page.locator(".graph-panel").boundingBox();
    const answerBounds = await page.locator(".conversation").boundingBox();
    assert.ok(graphBounds.x + graphBounds.width <= answerBounds.x, "graph and Agent remain side by side");
    assert.ok((await page.locator("#references-heading").boundingBox()).y < 960, "citations are visible with the answer");
    assert.equal(await page.locator(".question-context").getAttribute("data-context"), "technology-thanos");
    assert.match(await page.locator(".submitted-context").innerText(), /Thanos/);
    await page.locator(".graph-filters > summary").click();
    await page.getByRole("checkbox", { name: /선택 근거/ }).uncheck();
    await page.locator(".graph-filters > summary").click();
    const beforeCitation = await graphState(page);
    await page.getByRole("button", { name: /^답변 인용 1: synthetic-evidence-retention/ }).click();
    assert.match(await page.locator(".citation-focus").innerText(), /5개 노드 · 4개 관계/);
    assert.equal(await page.locator(".graph-filters label").filter({ hasText: "EXPLAINED_BY" }).locator("input").isChecked(), true);
    await page.waitForFunction(previous => document.querySelector(".viewport-readout")?.textContent !== previous, beforeCitation.viewport, { timeout: 5000 });
    assert.equal(await page.getByRole("group", { name: "AMS 예시 지식 그래프", exact: true }).evaluate(el => el === document.activeElement), true);
    await page.screenshot({ path: `${artifacts}/citation-path.png`, fullPage: true });
    await page.getByRole("button", { name: "인용 전 탐색으로 돌아가기", exact: true }).click();
    await assertRestoredCamera(page, beforeCitation);
    await page.getByRole("button", { name: "그래프 전체 보기", exact: true }).click();
    await page.getByRole("button", { name: "답변", exact: true }).click();
    await page.screenshot({ path: `${artifacts}/answer-desktop.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.screenshot({ path: `${artifacts}/answer-mobile.png`, fullPage: true });
    const mobileExplored = await graphState(page);
    await page.getByRole("button", { name: "새 질문", exact: true }).click();
    assert.deepEqual(await graphState(page), mobileExplored, "new question preserves the map");
    assert.equal(await page.getByRole("textbox", { name: "질문", exact: true }).evaluate(el => el === document.activeElement), true);
    await page.getByRole("textbox", { name: "질문", exact: true }).fill('<img src=x onerror="window.hacked=true">');
    await page.getByRole("textbox", { name: "질문", exact: true }).press("Enter");
    await state(page, "abstained"); await empty(page);
    assert.deepEqual(await graphState(page), mobileExplored);
    assert.equal(await page.locator(".question-bubble img").count(), 0);
    assert.equal(await page.evaluate(() => window.hacked), undefined);
    // A relationship is also an authoritative question context; its citation focuses only that path.
    await page.setViewportSize({ width: 1280, height: 960 });
    await page.getByRole("button", { name: "새 질문", exact: true }).click();
    await page.locator(".graph-filters > summary").click();
    await page.getByRole("button", { name: "모두 선택", exact: true }).click();
    await page.locator(".graph-filters > summary").click();
    await page.getByRole("searchbox", { name: "그래프에서 찾기" }).fill("MAY_USE");
    await page.getByRole("button", { name: /^후보/ }).click();
    assert.equal(await page.locator(".question-context").getAttribute("data-context"), "rag-opensearch");
    const request = page.waitForRequest(request => request.url().endsWith("/experimental/agent/runs") && request.method() === "POST");
    await submit(page);
    assert.equal((await request).postDataJSON().graph_context.kind, "edge");
    await state(page, "completed");
    assert.match(await page.locator(".answer-part").innerText(), /도입이 확정된 기술은 아니다/);
    await page.getByRole("button", { name: /synthetic-evidence-search.*그래프에서 근거 확인/ }).click();
    assert.match(await page.locator(".citation-focus").innerText(), /2개 노드 · 1개 관계/);
    await page.getByRole("button", { name: "새 질문", exact: true }).click();
    assert.equal(await page.locator(".citation-focus").count(), 0);
    // Native browser request keeps its genuine Origin. Cross-origin rejection is also checked by Python.
    const health = await page.request.get(`${base}/healthz`); assert.equal(health.status(), 200);
  });
  await scenario("core_flow", async page => {
    await page.setViewportSize({ width: 1440, height: 960 });
    await page.locator('.graph-stage[data-ready="true"]').waitFor();
    await page.screenshot({ path: `${artifacts}/core-overview-desktop.png`, fullPage: true });
    const overview = await graphState(page);
    const input = page.getByRole("textbox", { name: "질문", exact: true });
    await input.fill("AMS에서 Thanos를 선택한 이유는?"); await input.press("Enter");
    await state(page, "completed");
    assert.equal(await page.locator(".graph-stage").getAttribute("data-map-view"), "focus");
    assert.notEqual((await graphState(page)).viewport, overview.viewport);
    assert.equal((await graphState(page)).selection, "", "general question must not silently select a record");
    assert.match(await page.locator(".submitted-context").innerText(), /전체 합성 자료/);
    const answer = await page.locator(".answer-part").textContent();
    await page.screenshot({ path: `${artifacts}/core-answer-desktop.png`, fullPage: true });
    const search = page.getByRole("searchbox", { name: "그래프에서 찾기" });
    await search.fill("Thanos"); await page.getByRole("button", { name: /^Thanos/ }).click();
    await search.fill("");
    assert.match(await page.locator("#record-heading").innerText(), /Thanos/);
    assert.match(await page.locator(".detail-relation").innerText(), /근거와 연결된 기록/);
    await input.fill("이어 쓰던 질문");
    const selected = await graphState(page);
    for (const panel of ["답변", "상세", "답변", "상세"]) {
      await page.getByRole("button", { name: panel, exact: true }).click();
      assert.deepEqual(await graphState(page), selected, "panel switches preserve selection, camera, and filters");
      assert.equal(await input.inputValue(), "이어 쓰던 질문");
      assert.equal(await page.locator(".answer-part").textContent(), answer);
      assert.match(await page.locator(".submitted-context").textContent(), /전체 합성 자료/);
    }
    await page.screenshot({ path: `${artifacts}/core-details-desktop.png`, fullPage: true });
    await search.fill("RAG"); await page.getByRole("button", { name: /^RAG 후속 단계/ }).click(); await search.fill("");
    assert.match(await page.locator(".detail-relation").innerText(), /직접 연결되지 않은 기록/);
    assert.equal(await input.inputValue(), "이어 쓰던 질문");
    await page.getByRole("button", { name: "← 전체 지도", exact: true }).click();
    assert.equal(await page.locator(".graph-stage").getAttribute("data-map-view"), "overview");
    assert.equal((await graphState(page)).selection, "rag");
    assert.equal(await input.inputValue(), "이어 쓰던 질문");
    await page.getByRole("button", { name: "선택 해제", exact: true }).click();
    assert.equal((await graphState(page)).selection, "");
    assert.equal(await page.locator(".answer-part").textContent(), answer);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.screenshot({ path: `${artifacts}/core-answer-mobile.png`, fullPage: true });
    await page.getByRole("button", { name: "새 질문", exact: true }).click();
    await empty(page); assert.equal(await input.inputValue(), "");
  });
  for (const name of ["lookup", "model", "headers", "partial"]) await scenario(name, async page => {
    let explored = await explore(page);
    const cancellations = [];
    page.on("response", response => { if (response.url().endsWith("/cancel")) cancellations.push(response.status()); });
    await submit(page);
    if (name === "partial") {
      await page.locator(".answer-part").waitFor(); assert.match(await page.locator('[role="status"]').innerText(), /임시/);
      await page.getByRole("button", { name: /^답변 인용 1:/ }).click();
      await page.waitForFunction(previous => document.querySelector(".viewport-readout")?.textContent !== previous, explored.viewport, { timeout: 5000 });
      explored = await graphState(page);
    }
    else await page.getByRole("button", { name: "전체 취소" }).waitFor();
    // Keyboard access to cancellation as well as submission.
    await page.getByRole("button", { name: "전체 취소" }).focus();
    await page.getByRole("button", { name: "전체 취소" }).press("Enter");
    await empty(page);
    await state(page, "cancelled"); await empty(page);
    assert.equal(await page.locator(".citation-focus").count(), 0);
    assert.deepEqual(await graphState(page), explored, "cancellation only clears Agent output");
    assert.equal(cancellations.length, 1); assert.ok([200, 202].includes(cancellations[0]));
    await page.screenshot({ path: `${artifacts}/cancel-${name}.png`, fullPage: true });
    if (name === "partial") for (const [width, height] of [[1600, 1000], [1440, 960], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.locator(".conversation").screenshot({ path: `${artifacts}/recommendation-cancel-${width}.png` });
    }
    if (name === "lookup") {
      await submit(page);
      await page.getByRole("button", { name: "새 질문", exact: true }).click();
      await state(page, "idle"); await empty(page);
      await page.getByRole("textbox", { name: "질문", exact: true }).fill("없는 질문");
      await page.getByRole("textbox", { name: "질문", exact: true }).press("Enter");
      await state(page, "abstained"); await empty(page);
      assert.deepEqual(await graphState(page), explored);
    }
  });
  for (const name of ["invalidated", "eof"]) await scenario(name, async page => {
    const explored = await explore(page);
    await submit(page); await page.locator(".answer-part").waitFor();
    await state(page, "error"); await empty(page);
    if (name === "invalidated") {
      assert.equal(await page.locator(".graph-canvas").count(), 0);
      assert.equal(await page.locator(".question-context").getAttribute("data-context"), "");
      await page.getByRole("button", { name: "자료 다시 불러오기", exact: true }).click();
      await page.getByRole("alert").filter({ hasText: "공유 자료를 불러오지 못했습니다" }).waitFor();
      assert.equal(await page.locator(".graph-canvas").count(), 0);
    } else assert.deepEqual(await graphState(page), explored, "connection failure clears answer without moving the map");
    await page.screenshot({ path: `${artifacts}/error-${name}.png`, fullPage: true });
    for (const [width, height] of [[1600, 1000], [1440, 960], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.locator(".conversation").screenshot({ path: `${artifacts}/recommendation-error-${name}-${width}.png` });
    }
  });
  await scenario("retrieval", async (page, base) => {
    const input = page.getByRole("textbox", { name: "질문", exact: true });
    async function ask(text) {
      await input.fill(text);
      await page.getByRole("button", { name: "질문 보내기", exact: true }).click();
    }
    await ask("AMS");
    await state(page, "abstained");
    assert.match(await page.getByRole("status").filter({ hasText: "구체적으로" }).innerText(), /프로젝트나 기술/);
    await empty(page);
    await ask("AMS에서 장기저장으로 무엇을 선택했나요?");
    await state(page, "completed");
    assert.match(await page.locator(".answer-part").innerText(), /Thanos/);
    assert.match(await page.locator(".citation-list").innerText(), /synthetic-block-retention/);
    await page.locator(".citation-link").click();
    await page.locator(".record-details:not([hidden])").waitFor();
    assert.match(await page.locator(".detail-source").innerText(), /synthetic-block-retention/);
    assert.equal(await page.locator(".question-context").getAttribute("data-context"), "");
    await page.getByRole("button", { name: "대화로 돌아가기", exact: true }).click();
    await ask("그 이유는?");
    await state(page, "completed");
    assert.match(await page.locator(".answer-part").innerText(), /메트릭 추이를 분석/);
    await ask("테스트 검증 목표");
    await page.locator(".answer-part").filter({ hasText: "검증하는 가상 사례" }).waitFor();
    await page.getByRole("button", { name: "전체 취소", exact: true }).click();
    await state(page, "cancelled");
    await empty(page);
    await ask("그 이유는?");
    await state(page, "completed");
    assert.match(await page.locator(".answer-part").innerText(), /Thanos/);
    await ask("AMS의 데이터베이스는?");
    await state(page, "abstained");
    assert.match(await page.locator("[data-status=abstained]").innerText(), /현재 탐색 범위/);
    await empty(page);
    await page.locator('.graph-stage[data-ready=true]').waitFor();
    const conversations = "**/experimental/agent/conversations";
    const newConversation = page.getByRole("button", { name: "새 대화", exact: true });
    await page.route(conversations, route => route.fulfill({ status: 503 }), { times: 1 });
    await newConversation.click();
    await page.getByText("탐색 대화를 시작하지 못했습니다.", { exact: false }).waitFor();
    await page.locator('.graph-stage[data-ready=true]').waitFor();
    await page.route(conversations, route => route.fulfill({ status: 401 }), { times: 1 });
    await newConversation.click();
    await page.getByText("공유 자료에 접근할 수 없습니다.", { exact: false }).waitFor();
    assert.equal(await page.locator(".graph-stage").count(), 0);
    await page.getByRole("button", { name: "자료 다시 불러오기", exact: true }).click();
    await page.locator('.graph-stage[data-ready=true]').waitFor();
    const runs = "**/experimental/agent/runs";
    const loseConversation = () => page.route(runs, route => route.continue({
      postData: { ...route.request().postDataJSON(), thread_id: "thread-unavailable" },
    }), { times: 1 });
    await loseConversation();
    const revalidatedGraph = page.waitForResponse(response => response.url().includes("/experimental/graph?"));
    await ask("그 이유는?");
    await state(page, "error");
    assert.match(await page.locator("[data-status=error]").innerText(), /새 대화를 열어/);
    assert.ok((await revalidatedGraph).ok());
    await page.locator('.graph-stage[data-ready=true]').waitFor();
    assert.ok(await page.getByRole("button", { name: "질문 보내기", exact: true }).isDisabled());
    let graphReloads = 0;
    const denyGraph = route => {
      graphReloads++;
      return route.fulfill({ status: 404 });
    };
    await page.route("**/experimental/graph?*", denyGraph);
    await page.getByRole("button", { name: "새 대화", exact: true }).click();
    await ask("그 이유는?");
    await state(page, "abstained");
    assert.match(await page.locator("[data-status=abstained]").innerText(), /일치하는 탐색 주제/);
    await empty(page);
    assert.equal(graphReloads, 0);
    await loseConversation();
    await ask("그 이유는?");
    await page.getByText("공유 자료에 접근할 수 없습니다.", { exact: false }).waitFor();
    assert.equal(await page.locator(".graph-stage").count(), 0);
    assert.equal(graphReloads, 1);
    await page.reload();
    await page.getByText("공유 자료를 불러오지 못했습니다.", { exact: false }).waitFor();
    const exampleButton = page.locator("button.example");
    const visibleExample = await exampleButton.textContent();
    await exampleButton.click();
    assert.equal(await input.inputValue(), visibleExample.replace(/↗$/, "").trim());

    await page.unroute("**/experimental/graph?*", denyGraph);
    const response = await page.request.get(`${base}/experimental/graph?thread_id=synthetic-thread`);
    assert.ok(response.ok());
    const staleSnapshot = { ...await response.json(), generation: "synthetic-generation-old" };
    let releaseGraph;
    const waitForRelease = new Promise(resolve => { releaseGraph = resolve; });
    let startGraph;
    const graphStarted = new Promise(resolve => { startGraph = resolve; });
    const outdatedGraph = async route => {
      startGraph();
      await waitForRelease;
      await route.fulfill({ json: staleSnapshot });
    };
    await page.route("**/experimental/graph?*", outdatedGraph);
    await page.reload();
    await graphStarted;
    let blockedDuringGraph;
    try {
      await exampleButton.click();
      assert.ok(await input.inputValue());
      blockedDuringGraph = await page.getByRole("button", { name: "질문 보내기", exact: true }).isDisabled();
    } finally {
      releaseGraph();
    }
    await page.locator('.graph-stage[data-ready=true]').waitFor();
    assert.ok(blockedDuringGraph, "a question should not start against an unsettled graph");
    await ask("AMS Thanos");
    await state(page, "error");
    await empty(page);
    assert.equal(await page.locator(".graph-stage").count(), 0);
    await page.unroute("**/experimental/graph?*", outdatedGraph);

    const conversationEndpoint = "**/experimental/agent/conversations";
    const denyConversation = route => route.fulfill({ status: 503 });
    await page.route(conversationEndpoint, denyConversation);
    await page.reload();
    await page.getByText("탐색 대화를 시작하지 못했습니다.", { exact: false }).waitFor();
    await page.evaluate(() => {
      history.pushState(null, "", "/");
      dispatchEvent(new PopStateEvent("popstate"));
    });
    await page.locator(".question-context").getByText("전체 합성 자료에서 질문").waitFor();
    assert.equal(await page.getByText("탐색 대화를 시작하지 못했습니다.", { exact: false }).count(), 0);
    await ask("AMS에서 Thanos를 선택한 이유는?");
    await state(page, "completed");
    await page.unroute(conversationEndpoint, denyConversation);
    await page.evaluate(() => history.back());
    await page.locator(".question-context").getByText("합성 탐색 대화 · 이전 질문과 연결").waitFor();
    await ask("그 이유는?");
    await state(page, "abstained");
    assert.match(await page.locator("[data-status=abstained]").innerText(), /일치하는 탐색 주제/);
  });
  console.log(JSON.stringify({ scenarios: results, screenshots: artifacts }));
} finally { await browser.close(); }
