import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

test("dashboard with isolated sample requests", async (t) => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH,
  });
  t.after(() => browser.close());
  const page = await browser.newPage({
    viewport: { width: 1440, height: 950 },
  });
  page.setDefaultTimeout(4000);
  let enabled = false;
  const errors = [],
    writes = [],
    checks = {};
  page.on("pageerror", (e) => errors.push(e.message));
  const items = [
    "The Time Machine",
    "The Secret Garden",
    "A Room with a View",
    "The Wind in the Willows",
    "The Odyssey",
    "The Lost World",
    "Little Women",
  ].map((title, i) => ({
    title,
    id: String(i),
    created: Math.floor(Date.now() / 1000) - 600 - i * 4200,
    progress: 64,
    status: [
      "downloading",
      "imported",
      "review",
      "imported",
      "queued",
      "duplicate",
      "imported",
    ][i],
  }));
  await page.route("**/*", async (route) => {
    const req = route.request(),
      url = new URL(req.url());
    if (url.origin !== "https://shelf.test") return route.abort();
    const path = url.pathname.slice("/discover/".length);
    if (!path.startsWith("api/"))
      return route.fulfill({ path: "dist/" + (path || "index.html") });
    assert.equal(req.headers()["x-localshelf-ui"], "1");
    assert.equal(req.headers().authorization, undefined);
    const cookie = "__Host-localshelf=fixture";
    const flags = "; Path=/; Secure; HttpOnly; SameSite=Strict";
    if (path === "api/login") {
      if (
        req.headers().authorization ||
        req.postDataJSON().password !== "sample"
      )
        return route.fulfill({ status: 401, json: {} });
      return route.fulfill({ headers: { "set-cookie": cookie + flags }, json: { signed_in: true } });
    }
    if ((await req.headerValue("cookie")) !== cookie)
      return route.fulfill({ status: 401, json: {} });
    if (path === "api/logout")
      return route.fulfill({ headers: { "set-cookie": cookie + flags + "; Max-Age=0" }, json: { signed_out: true } });
    if (path === "api/upload") {
      assert.equal(req.headers()["content-type"], "application/octet-stream");
      assert.equal(req.headers()["x-file-name"], "Test%20book.pdf");
      assert.equal(req.postDataBuffer().toString(), "%PDF-fixture");
      return route.fulfill({ json: { status: "imported" } });
    }
    const body = req.postDataJSON();
    if (path === "api/kindle-key") {
      enabled = body.action === "generate";
      return route.fulfill({
        json: { enabled, key: enabled ? "sample-only" : undefined },
      });
    }
    if (path === "api/check") {
      checks[body.service] = {
        ok: true,
        checked: Date.now() / 1000,
        message: "Verified",
      };
      return route.fulfill({ json: checks[body.service] });
    }
    if (path === "api/dashboard") {
      const matches = items.filter(
        (x) =>
          (!body.group || body.group === "all" || x.status === body.group) &&
          x.title.includes(body.query || ""),
      );
      return route.fulfill({
        json: {
          items: matches,
          worker: "running",
          kindle_enabled: enabled,
          checks,
          page: 1,
          total: matches.length,
          counts: { all: 7, active: 2, imported: 3, review: 1, duplicate: 1 },
        },
      });
    }
    if (path === "api/search" && body.mode === "options" && !body.cursor) {
      return route.fulfill({
        json: {
          items: [
            {
              id: "direct",
              title: "Sample",
              filename: "Sample.epub",
              source: "Z-Library",
              format: "epub",
              size: 0,
            },
          ],
          more: true,
          cursor: "next",
        },
      });
    }
    if (path === "api/search")
      return route.fulfill({
        json: {
          items: [{ id: "release", title: "Emma", size: 1048576, seeders: 3 }],
        },
      });
    if (path === "api/request" && !body.retry_id)
      return route.fulfill({ json: { id: "old", retry_available: true, status: "review", note: "Transfer missing" } });
    if (path === "api/request") assert.equal(body.retry_id, "old");
    if (path === "api/delete") {
      assert.equal(body.id, "1");
      items.splice(items.findIndex((x) => x.id === body.id), 1);
      writes.push([path, body.id]);
      return route.fulfill({ json: { deleted: true } });
    }
    writes.push([path, body.id]);
    return route.fulfill({ json: { status: "queued" } });
  });
  const click = (name) =>
    page.getByRole("button", { name, exact: typeof name === "string" }).click();
  await page.goto("https://shelf.test/discover/");
  await page.getByLabel("Administrator password").fill("invalid");
  await click("Sign in");
  await page.getByRole("alert").waitFor();
  await page.getByLabel("Administrator password").fill("sample");
  await click("Sign in");
  const chooser = page.waitForEvent("filechooser");
  await click("Import book");
  await (await chooser).setFiles({
    name: "Test book.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-fixture"),
  });
  await page.getByText("Book imported into Calibre.").waitFor();
  await click("Dismiss");
  await click("Manage");
  await click("Generate key");
  await page.getByText("sample-only").waitFor();
  await click("Done");
  await page.getByText("sample-only").waitFor({ state: "detached" });
  page.once("dialog", (dialog) => dialog.accept());
  await click("Revoke key");
  await page.getByText("Generate key").waitFor();
  await click("Check all");
  await page.locator(".check.ok").nth(2).waitFor();
  await click("Overview");
  await page.locator(".job").nth(6).waitFor();
  await page.evaluate(() => document.fonts.ready);
  if (process.env.SCREENSHOT)
    await page.screenshot({ path: process.env.SCREENSHOT });
  await click("Review requests");
  await page.getByText("1 result").waitFor();
  await click(/A Room with a View/);
  await click("Recheck transfer");
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  await page.getByLabel("Filter by title").fill("Garden");
  await page
    .locator(".job:only-of-type")
    .filter({ hasText: "Garden" })
    .waitFor();
  assert.match(await page.locator(".job").innerText(), /Secret Garden/);
  await click("Discover books");
  await page.reload();
  await page.getByLabel("Search releases").waitFor();
  assert.equal(await page.evaluate(() => document.cookie), "");
  await page.getByLabel("Search releases").fill("Emma");
  await click("Search");
  await page.getByText("2 releases").waitFor();
  await click("Z-Library");
  assert.equal(await page.locator(".release").count(), 1);
  assert.match(await page.locator(".release").innerText(), /Sample.epub/);
  await click("Prowlarr");
  assert.match(await page.locator(".release").innerText(), /Emma/);
  await click("Both");
  await click(/Sample.epub/);
  await page.getByText(/Download directly and import/).waitFor();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Close", exact: true })
    .last()
    .click();
  await click(/Emma/);
  assert.deepEqual(writes, [["api/recheck", "2"]]);
  await click("Request book");
  await page.getByText("Transfer missing", { exact: true }).waitFor();
  await click("Retry missing transfer");
  await page.getByLabel("Filter by title").waitFor();
  assert.deepEqual(writes[1], ["api/request", "release"]);
  await click(/The Time Machine/);
  assert.equal(await page.getByText("Delete request").count(), 0);
  await page.getByRole("dialog").getByText("Close", { exact: true }).click();
  await click(/The Secret Garden/);
  page.once("dialog", (dialog) => dialog.dismiss());
  await click("Delete request");
  assert.equal(items.length, 7);
  page.once("dialog", (dialog) => dialog.accept());
  await click("Delete request");
  await page.getByText("Request deleted from history.").waitFor();
  await page.getByText("The Secret Garden").waitFor({ state: "hidden" });
  assert.deepEqual(writes.at(-1), ["api/delete", "1"]);
  await page.setViewportSize({ width: 390, height: 844 });
  await click("Open navigation");
  await click("Overview");
  assert.ok(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await click("Open navigation");
  await click("Sign out");
  await page.getByLabel("Administrator password").waitFor();
  await page.reload();
  await page.getByLabel("Administrator password").waitFor();
  assert.equal(
    await page.evaluate(() => localStorage.length + sessionStorage.length),
    0,
  );
  assert.deepEqual(errors, []);
});
