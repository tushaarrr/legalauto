/**
 * Step definitions for intake-flow.feature.
 *
 * /process and /ask are stubbed in the browser: they are the LLM calls. What is
 * under test is the page — what it shows, what it sends, and how it lays out.
 */
import { expect } from "@playwright/test";
import { test as base, createBdd } from "playwright-bdd";
import { SAMPLES } from "../../lib/samples";

type Stub = { fail: boolean; overrides: Record<string, unknown>; askBodies: any[] };

export const test = base.extend<{ stub: Stub }>({
  stub: async ({ page }, use) => {
    const stub: Stub = { fail: false, overrides: {}, askBodies: [] };
    await page.route(/\/process$/, (route) =>
      stub.fail
        ? route.fulfill({ status: 502, json: { detail: "The model declined this intake: test" } })
        : route.fulfill({ json: { record: { ...priyaRecord(), ...stub.overrides } } }),
    );
    await page.route(/\/ask$/, (route) => {
      const body = route.request().postDataJSON();
      stub.askBodies.push(body);
      route.fulfill({ json: { answer: `Answer ${stub.askBodies.length} (saw ${body.history.length} turns)` } });
    });
    await use(stub);
  },
});

/** What /process returns for the complete family sample. */
function priyaRecord() {
  return {
    intake_id: `LF-flow${Date.now().toString(36)}`,
    received_at: new Date().toISOString(),
    status: "needs_review",
    client_name: "Priya Menon",
    client_email: "priya.menon@example.com",
    client_phone: "(415) 555-0198",
    opposing_party: null,
    matter_type: "Family",
    matter_type_confidence: "high",
    jurisdiction: "San Francisco, California",
    key_dates: ["March 3, 2026"],
    summary: "Client seeks help with divorce and custody.",
    missing_fields: ["opposing_party"],
    draft_reply: "Thank you for contacting us, Priya.",
    conflict: { status: "CLEAR", matches: [], returning_client_matters: [], checked_against: 100, limitations: [] },
    review_flags: [],
    recalled_fields: [],
    recalled_from: [],
  };
}

const { Given, When, Then } = createBdd(test);

Given("the reviewer opens the intake page", async ({ page }) => {
  await page.goto("/");
});

Given("the reviewer loads the sample {string}", async ({ page, stub }, label: string) => {
  void stub; // the fixture registers the routes before the page loads
  await page.goto("/");
  await page.getByLabel("Sample intake").selectOption(label);
  await expect(page.getByLabel("Intake text")).toHaveValue(SAMPLES.find((s) => s.label === label)!.text);
});

Given("the extraction service will fail", async ({ stub }) => {
  stub.fail = true;
});

Given("the reviewer agent will flag the phone number", async ({ stub }) => {
  stub.overrides.review_flags = [{ field: "client_phone", reason: "\"(415) 555-0199\" does not match any phone number in the intake." }];
});

Given("the client's email was remembered from an earlier approved matter", async ({ stub }) => {
  stub.overrides.recalled_fields = ["client_email"];
  stub.overrides.recalled_from = ["LF-earlier01"];
});

When("the reviewer processes the intake", async ({ page }) => {
  await page.getByRole("button", { name: /Process intake/i }).click();
});

When("the reviewer asks {string}", async ({ page, stub }, q: string) => {
  const before = stub.askBodies.length;
  await page.getByLabel("Question").fill(q);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect.poll(() => stub.askBodies.length).toBe(before + 1);
  await expect(page.getByText(`Answer ${before + 1}`)).toBeVisible();
});

Then("the client name field reads {string}", async ({ page }, v: string) => {
  await expect(page.getByLabel("Client name")).toHaveValue(v);
});

Then("the email field reads {string}", async ({ page }, v: string) => {
  await expect(page.getByLabel("Email")).toHaveValue(v);
});

Then("the verdict reads {string}", async ({ page }, v: string) => {
  await expect(page.getByText(v)).toBeVisible();
});

Then("the draft reply is shown for editing", async ({ page }) => {
  await expect(page.getByLabel("Draft reply")).toHaveValue("Thank you for contacting us, Priya.");
  await expect(page.getByLabel("Draft reply")).toBeEditable();
});

Then("{string} is listed as missing", async ({ page }, field: string) => {
  await expect(page.getByRole("button", { name: `Remove ${field} from missing fields` })).toBeVisible();
});

Then("the process button is disabled", async ({ page }) => {
  await expect(page.getByRole("button", { name: /Process intake/i })).toBeDisabled();
});

Then("an error says {string}", async ({ page }, text: string) => {
  // Next.js also renders an (empty) role="alert" route announcer.
  await expect(page.getByRole("alert").filter({ hasText: text })).toBeVisible();
});

Then("a reviewer warning about {string} is shown", async ({ page }, field: string) => {
  await expect(page.getByText(`Reviewer: check ${field}`)).toBeVisible();
});

Then("the page says the email came from matter {string}", async ({ page }, id: string) => {
  await expect(page.getByText(`Filled from earlier approved matter ${id}`)).toBeVisible();
});

Then("the second question was sent with {int} earlier turns", async ({ stub }, n: number) => {
  expect(stub.askBodies[1].history).toHaveLength(n);
  expect(stub.askBodies[1].history[0]).toEqual({ role: "user", content: "Who is the client?" });
});

Then("both answers are shown", async ({ page }) => {
  await expect(page.getByText("Answer 1 (saw 0 turns)")).toBeVisible();
  await expect(page.getByText("Answer 2 (saw 2 turns)")).toBeVisible();
});

Then("the page does not scroll sideways", async ({ page }) => {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, "horizontal overflow in px").toBeLessThanOrEqual(0);
});
