import { expect, test } from "@playwright/test";

test("landing page explains evidence-driven repair", async ({ page }) => {
  await page.goto("/");

  await expect(
    page.getByRole("heading", {
      name: "AI can suggest a fix. PatchPilot makes it earn “verified.”",
    }),
  ).toBeVisible();
  await expect(page.getByText("SAMPLE · NOT A LIVE RUN")).toBeVisible();
});
