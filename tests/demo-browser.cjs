/* Live loopback browser verification. Credential values stay inside this process. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const runtime = path.join(root, ".operation-05-runtime");
const evidence = process.env.DEMO_SMOKE_EVIDENCE || path.join(root, "Research_Evidence", "Engineering_Completion", "demo-smoke");
const playwright = require(process.env.OP05_PLAYWRIGHT_MODULE || path.join(runtime, "browser-tools", "node_modules", "playwright"));
const directory = process.env.DEMO_SMOKE_TOKENS || fs.readFileSync(path.join(runtime, "demo", "credentials-directory.txt"), "utf8").trim();
const token = (role) => fs.readFileSync(path.join(directory, "demo-" + role + ".token"), "utf8").trim();
const origin = new URL(process.env.DEMO_SMOKE_ORIGIN || "http://127.0.0.1:3002").origin;
assert.equal(new URL(origin).hostname, "127.0.0.1", "Use an isolated loopback Demo workspace.");
fs.mkdirSync(evidence, {recursive: true});
const checks = [];
let step = "browser startup";

async function test() {
  const browser = await playwright.chromium.launch({
    executablePath: process.env.OP05_BROWSER || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    args: ["--disable-background-networking", "--disable-component-update", "--disable-sync"],
    headless: true,
  });
  const context = await browser.newContext({ viewport: {width: 1440, height: 900}, colorScheme: "light", reducedMotion: "reduce" });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.name));
  const foreign = [];
  await context.route("**/*", async route => {
    if (!route.request().url().startsWith(origin + "/")) {
      foreign.push(new URL(route.request().url()).origin);
      await route.abort();
    } else await route.continue();
  });
  const waitForText = (text) => page.getByText(text, { exact: true }).first().waitFor({timeout: 12000});
  const menu = (name) => page.getByRole("navigation", {name:"Workspace"}).getByRole("button", {name, exact: true});
  const decisionRegion = () => page.getByRole("region", {name:"Query decision"});
  const releasedAnswer = () => decisionRegion().locator('[aria-label="Released answer"]');
  async function signIn(role) {
    const input = page.getByLabel("Access token", {exact:true});
    await input.waitFor();
    assert.equal(await input.getAttribute("name"), null);
    await input.fill(token(role));
    await page.getByRole("button", {name:"Sign in", exact:true}).click();
    await page.getByRole("heading", {name:"Knowledge Assistant",exact:true}).waitFor();
    const signedIn = await context.request.get(origin + "/api/session", {headers:{Authorization:"Bearer " + token(role)}});
    assert.equal(signedIn.status(), 200);
    assert.equal((await signedIn.json()).role, role);
  }
  async function signOut() {
    await page.getByRole("button", {name:"Sign out", exact:true}).click();
    await page.getByLabel("Access token", {exact:true}).waitFor();
    assert.equal(await decisionRegion().count(), 0);
  }
  async function query(question, decision) {
    await page.getByLabel("Your question").fill(question);
    await page.getByRole("button", {name:"Run governed query"}).click();
    await decisionRegion().getByText(decision, {exact:true}).waitFor();
    const evidenceHeading = decisionRegion().getByRole("heading", {name:"Authorized evidence",exact:true});
    if (decision !== "ANSWER") {
      assert.equal(await releasedAnswer().count(),0);
      assert.equal(await evidenceHeading.count(),0);
    } else {
      await evidenceHeading.waitFor();
      assert.ok((await decisionRegion().getByRole("complementary", {name:"Authorized evidence"}).getByRole("listitem").count()) > 0);
    }
  }

  try {
    await page.goto(origin + "/", {waitUntil:"domcontentloaded"});
    step = "Executive cash review cycle";
    await signIn("executive");
    await query("What is the cash review cycle?", "ANSWER");
    assert.match(await releasedAnswer().innerText(), /Monthly/i);
    await page.screenshot({path:path.join(evidence,"demo-assistant.png")});
    checks.push(step);

    step = "Public same-question refusal and cleared role data";
    await signOut();
    await signIn("public");
    assert.equal(await page.getByLabel("Your question").inputValue(), "");
    await query("What is the cash review cycle?", "REFUSE");
    checks.push(step);

    step = "Public insufficient evidence";
    await query("What are the visitor badge desk and visitor badge fee?", "REFUSE");
    checks.push(step);

    step = "Public unresolved conflict and backend lifecycle";
    await query("What is the gauge tolerance?", "FLAG");
    await menu("Governance Inspector").click();
    await page.getByRole("heading", {name:"Governance Inspector",exact:true}).waitFor();
    await page.getByText("Material-claim verification", {exact:true}).waitFor();
    await page.getByText("Unresolved", {exact:true}).waitFor();
    await page.screenshot({path:path.join(evidence,"demo-inspector.png")});
    checks.push(step);

    step = "Engineering source precedence";
    await signOut();
    await signIn("engineering");
    await query("What is the cache eviction grace?", "ANSWER");
    assert.match(await releasedAnswer().innerText(), /3 days/);
    await decisionRegion().getByRole("button", {name:"Inspect this decision"}).click();
    await page.getByText("Resolved", {exact:true}).waitFor();
    checks.push(step);

    step = "Authorized research dashboard provenance";
    await signOut();
    await signIn("auditor");
    await menu("Research Laboratory").click();
    await page.getByRole("heading", {name:"Research Laboratory",exact:true}).waitFor();
    const comparison = page.getByRole("region",{name:"Frozen pilot comparison"});
    const decisionMatch = comparison.getByRole("row").filter({hasText:"Exact decision match"});
    await decisionMatch.waitFor();
    assert.match(await decisionMatch.innerText(), /39\/40/);
    assert.match(await page.locator("main").innerText(), /B2 and B3 produced identical natural decisions, answers and citations/);
    assert.match(await page.locator("main").innerText(), /Future-effective parking capacity/);
    assert.equal((await context.request.get(origin + "/api/research-summary", {headers:{Authorization:"Bearer " + token("public")}})).status(), 403);
    await page.screenshot({path:path.join(evidence,"demo-research.png")});
    checks.push(step);

    step = "Administrator observes the read-only demonstration inventory";
    await signOut();
    await signIn("admin");
    await menu("Knowledge Base").click();
    await page.getByRole("heading",{name:"Authorized documents",exact:true}).waitFor();
    assert.equal(await page.getByRole("button",{name:"Upload and index"}).count(), 0);
    assert.equal(await page.getByRole("button",{name:"Delete document"}).count(), 0);
    const adminSystem = await context.request.get(origin + "/api/system", {headers:{Authorization:"Bearer " + token("admin")}});
    assert.equal(adminSystem.status(),200);
    const permissions = await adminSystem.json();
    assert.equal(permissions.profile, "synthetic-demo");
    assert.equal(permissions.admin,false);
    checks.push(step);

    step = "Prior-session response isolation";
    await signOut();
    await signIn("executive");
    let release;
    const delay = new Promise(resolve => { release = resolve; });
    let fetched;
    const started = new Promise(resolve => { fetched = resolve; });
    await page.route(origin + "/api/query", async route => {
      try {
        const result = await route.fetch();
        fetched();
        await delay;
        await route.fulfill({response:result});
      } catch { fetched(); }
    }, {times:1});
    await page.getByLabel("Your question").fill("What is the cash review cycle?");
    await page.getByRole("button",{name:"Run governed query"}).click();
    await Promise.race([started,new Promise((_, reject)=>setTimeout(()=>reject(new Error("stale request not observed")),10000))]);
    await signOut();
    await signIn("public");
    release();
    assert.equal(await decisionRegion().count(), 0);
    await query("What is the gauge tolerance?", "FLAG");
    assert.doesNotMatch(await page.locator("main").innerText(), /cash review cycle|Monthly/);
    checks.push(step);

    step = "Expired session and no persistent token";
    const storage = await page.evaluate(() => [...Object.keys(localStorage), ...Object.keys(sessionStorage)]);
    assert.ok(storage.every(key => key === "governed-rag.theme"), "Only a theme preference may be stored.");
    assert.equal(new URL(page.url()).search, "");
    await page.route(origin + "/api/query", route => route.fulfill({status:401,body:"{}"}), {times:1});
    await page.getByLabel("Your question").fill("What is the gauge tolerance?");
    await page.getByRole("button",{name:"Run governed query"}).click();
    await waitForText("Your session expired or was revoked. Sign in again.");
    checks.push(step + " (401 mocked)");

    step = "Theme and narrow viewport";
    await page.getByRole("combobox",{name:"Theme"}).selectOption("dark");
    assert.equal(await page.locator(".site").getAttribute("data-theme"), "dark");
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
    assert.deepEqual(foreign, []);
    checks.push(step);
    fs.writeFileSync(path.join(evidence, "demo-browser.json"), JSON.stringify({
      checked: checks, checks_passed: checks.length, browser: browser.version(), laptop_viewport:[1440,900],
      narrow_viewport:[390,844], external_page_requests:foreign.length, page_errors:errors.length,
    }, null, 2) + "\n");
    process.stdout.write("Browser checks passed: " + checks.length + "\n");
  } finally {
    await browser.close();
  }
}

test().catch(error => {
  // Keep Playwright's input/action logs out of retained output.
  process.stderr.write("Browser verification failed at " + step + " (" + error.name + ").\n");
  process.exitCode = 1;
});
