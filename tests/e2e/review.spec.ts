import { expect, test } from "@playwright/test";

test("replay Gemini without a key, then review and reverify a fresh deterministic result", async ({ page }, testInfo) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Referral packet review" })).toBeVisible();
  await page.getByRole("combobox", { name: "Patient case", exact: true }).selectOption("syn-002");
  await expect(page.getByTestId("packet-text")).toContainText("Oren Fallowmere");
  await page.getByRole("combobox", { name: "Patient case", exact: true }).selectOption("syn-001");
  await page.getByRole("combobox", { name: "Referral packet", exact: true }).selectOption("02");
  await expect(page.getByTestId("packet-text")).toContainText("1000 mg");
  await page.getByRole("combobox", { name: "Verification mode", exact: true }).selectOption("v1");
  await page.getByRole("button", { name: "Run verification" }).click();
  await expect(page.getByText("Precomputed result", { exact: true })).toBeVisible();
  await expect(page.getByText(/This replay made zero live requests/)).toBeVisible();
  await expect(page.getByText("3 recorded requests")).toBeVisible();

  await page.getByRole("combobox", { name: "Referral packet", exact: true }).selectOption("04");
  await expect(page.getByTestId("packet-text")).toContainText("three times daily");
  await page.getByRole("button", { name: "Documents and uploads" }).click();
  await page.getByLabel("Source files").setInputFiles("fixtures/inputs/syn-001/admission.txt");
  await page.getByRole("button", { name: "Load selected files" }).click();
  await expect(page.getByText("Approved synthetic files loaded.")).toBeVisible();
  await page.getByRole("button", { name: "Documents and uploads" }).click();

  await page.getByRole("combobox", { name: "Verification mode", exact: true }).selectOption("v2");
  await page.getByRole("button", { name: "Run verification" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /no matching precomputed run/ })).toBeVisible();
  await page.getByRole("combobox", { name: "Verification mode", exact: true }).selectOption("v4");
  await page.getByRole("button", { name: "Run verification" }).click();
  await expect(page.getByText("Verification is incomplete.")).toBeVisible();
  await page.getByRole("combobox", { name: "Category", exact: true }).selectOption("medications");
  await page.getByRole("combobox", { name: "Status", exact: true }).selectOption("CONTRADICTED");
  await page.getByRole("button", { name: /Hydralazine.*Frequency/ }).click();
  await expect(page.getByRole("combobox", { name: "Source document", exact: true })).toHaveValue(/^[a-f0-9]{64}$/);
  await expect(page.getByTestId("source-text").locator("mark").filter({ hasText: "twice daily" })).toBeVisible();
  await expect(page.getByTestId("packet-text").locator("mark").filter({ hasText: "three times daily" })).toBeVisible();
  await expect(page.getByRole("button", { name: /orders-old.txt/ })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("review-workspace.png"), fullPage: true });

  await page.getByLabel("Review note").fill("Checked the finalized synthetic order.");
  await page.getByRole("button", { name: "Accept correction" }).click();
  await expect(page.getByText("Correction saved to a new packet draft.")).toBeVisible();
  await page.getByRole("button", { name: "Audit history" }).click();
  await expect(page.getByText("Checked the finalized synthetic order.")).toBeVisible();
  await expect(page.getByText("Applied · twice daily")).toBeVisible();
  await page.getByRole("button", { name: "Review workspace" }).click();
  await page.getByRole("button", { name: "Reverify draft" }).click();
  await expect(page.getByTestId("packet-text")).toContainText("25 mg by mouth twice daily");
  await page.getByRole("combobox", { name: "Status", exact: true }).selectOption("MATCHED");
  await page.getByRole("button", { name: /Hydralazine.*Frequency/ }).click();
  const detail = page.getByRole("article", { name: "Selected finding" });
  await expect(detail.getByText("Matched", { exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Previous runs", exact: true }).locator("option")).toHaveCount(3);

  await page.getByRole("button", { name: "Compare modes" }).click();
  const benchmark = page.getByRole("table", { name: "Held-out synthetic benchmark" });
  await expect(benchmark.getByRole("row", { name: /V1.*Unavailable/ })).toBeVisible();
  await expect(benchmark.getByRole("row", { name: /V4 offline/ })).toContainText("%");
  const pilot = page.getByRole("table", { name: "Live Gemini pilot" });
  await expect(pilot.getByRole("row", { name: /^V4/ })).toContainText("3/5");
  await page.getByRole("button", { name: "Run comparison" }).click();
  const metrics = page.getByRole("table", { name: "Verification metrics by mode" });
  await expect(metrics.getByText("Partial result")).toHaveCount(2);
  await page.getByRole("checkbox", { name: "Differences only" }).uncheck();
  await expect(page.getByRole("table", { name: "Classification differences by field" })
    .getByRole("row", { name: /Hydralazine.*Frequency/ })).toBeVisible();
});
