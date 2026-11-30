/* Live loopback browser verification. Credential values stay inside this process. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const runtime = path.join(root, ".operation-05-runtime");
const evidence = path.join(root, "Research_Evidence");
const playwright = require(process.env.OP05_PLAYWRIGHT_MODULE || path.join(runtime, "browser-tools", "node_modules", "playwright"));
const directory = fs.readFileSync(path.join(runtime, "demo", "credentials-directory.txt"), "utf8").trim();
const token = (role) => fs.readFileSync(path.join(directory, "demo-" + role + ".token"), "utf8").trim();
const origin = "http://127.0.0.1:3002";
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
  const menu = (name) => page.getByRole("navigation").getByRole("button", {name, exact: true});
  async function signIn(role) {
    const input = page.getByLabel("Demo access token");
    await input.waitFor();
    assert.equal(await input.getAttribute("name"), null);
    await input.fill(token(role));
    await page.getByRole("button", {name:"Sign in", exact:true}).click();
    await page.locator(".side-identity strong").filter({hasText: new RegExp("^" + role + "$", "i")}).waitFor();
  }
  async function signOut() {
    await page.getByRole("button", {name:"Sign out", exact:true}).click();
    await page.getByLabel("Demo access token").waitFor();
    assert.equal(await page.locator(".decision").count(), 0);
  }
  async function query(question, decision) {
    await page.getByLabel("Your question").fill(question);
    await page.getByRole("button", {name:"Run governed query"}).click();
    await page.locator(".decision-badge").filter({hasText:new RegExp("^" + decision + "$")}).waitFor();
    if (decision !== "ANSWER") {
      assert.equal(await page.locator(".answer-text, .citations").count(), 0);
    } else {
      assert.ok((await page.locator(".citations li").count()) > 0);
    }
  }

  try {
    await page.goto(origin + "/", {waitUntil:"domcontentloaded"});
    step = "Executive cash review cycle";
    await signIn("executive");
    await query("What is the cash review cycle?", "ANSWER");
    assert.match(await page.locator(".answer-text").innerText(), /Monthly/);
    await page.screenshot({path:path.join(evidence,"OP05-assistant.png")});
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
    await menu("Governance inspector").click();
    await page.getByRole("heading", {name:"Governance inspector"}).waitFor();
    assert.match(await page.locator(".timeline").innerText(), /Verification|verification/);
    assert.match(await page.locator(".detail-grid").innerText(), /Unresolved/);
    await page.screenshot({path:path.join(evidence,"OP05-inspector.png")});
    checks.push(step);

    step = "Engineering source precedence";
    await signOut();
    await signIn("engineering");
    await query("What is the cache eviction grace?", "ANSWER");
    assert.match(await page.locator(".answer-text").innerText(), /3 days/);
    assert.match(await page.locator(".decision .detail-grid").innerText(), /Resolved/);
    checks.push(step);

    step = "Authorized research dashboard provenance";
    await signOut();
    await signIn("auditor");
    await menu("Research laboratory").click();
    await page.getByRole("heading", {name:"Research laboratory"}).waitFor();
    await waitForText("Exact decision match");
    assert.match(await page.getByRole("row").filter({hasText:"Exact decision match"}).innerText(), /39\/40/);
    assert.match(await page.locator("main").innerText(), /B2 and B3 produced identical natural decisions, answers and citations/);
    assert.match(await page.locator("main").innerText(), /Future-effective parking capacity/);
    assert.equal((await context.request.get(origin + "/api/research-summary", {headers:{Authorization:"Bearer " + token("public")}})).status(), 403);
    await page.screenshot({path:path.join(evidence,"OP05-research.png")});
    checks.push(step);

    step = "Administrator upload and deletion through the rendered dashboard";
    await signOut();
    await signIn("admin");
    await menu("Knowledge management").click();
    await waitForText("Document administration");
    await page.getByLabel("Local document").setInputFiles({name:"operation05_browser_fixture.txt",mimeType:"text/plain",buffer:Buffer.from("OP05 browser verification. This synthetic document is temporary and is not confidential. It exists only to verify controlled upload and deletion.")});
    await page.getByLabel("Authority", {exact:true}).selectOption("public");
    await page.getByRole("button",{name:"Upload and index"}).click();
    const upload = page.getByText(/Document ID [A-Za-z0-9_-]+\./);
    await upload.waitFor();
    const docId = (await upload.innerText()).match(/Document ID ([A-Za-z0-9_-]+)/)[1];
    await waitForText("operation05_browser_fixture.txt");
    await page.getByLabel("Document ID to delete").fill(docId);
    await page.getByLabel("Confirm removal from the active index").check();
    await page.getByRole("button",{name:"Delete document"}).click();
    await page.getByText(/Deletion completed for/).waitFor();
    await page.getByText("operation05_browser_fixture.txt",{exact:true}).waitFor({state:"hidden"});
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
    assert.equal(await page.locator(".decision").count(), 0);
    await query("What is the gauge tolerance?", "FLAG");
    assert.doesNotMatch(await page.locator("main").innerText(), /cash review cycle|Monthly/);
    checks.push(step);

    step = "Expired session and no persistent token";
    assert.equal(await page.evaluate(() => Object.keys(localStorage).length + Object.keys(sessionStorage).length), 0);
    assert.equal(new URL(page.url()).search, "");
    await page.route(origin + "/api/query", route => route.fulfill({status:401,body:"{}"}), {times:1});
    await page.getByLabel("Your question").fill("What is the gauge tolerance?");
    await page.getByRole("button",{name:"Run governed query"}).click();
    await waitForText("Your access token expired or was revoked. Sign in again.");
    checks.push(step + " (401 mocked)");

    step = "Theme and narrow viewport";
    await page.getByRole("combobox",{name:"Theme"}).selectOption("dark");
    assert.equal(await page.locator(".site").getAttribute("data-theme"), "dark");
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
    assert.deepEqual(foreign, []);
    checks.push(step);
    fs.writeFileSync(path.join(evidence, "OP05-03-browser.json"), JSON.stringify({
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