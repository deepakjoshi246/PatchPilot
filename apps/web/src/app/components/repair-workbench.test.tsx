import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import RepairWorkbench from "./repair-workbench";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const inventory = {
  files: [{ path: "pyproject.toml", size: 15 }],
  project_inventory: {
    detected_stacks: ["python"],
    package_managers: ["uv"],
    unsupported: false,
    candidate_test_commands: [
      {
        command: "python -m pytest",
        evidence: "pyproject.toml",
        requires_confirmation: false,
      },
    ],
  },
};

const inventoryWithConfirmableCommand = {
  ...inventory,
  project_inventory: {
    ...inventory.project_inventory,
    candidate_test_commands: [
      ...inventory.project_inventory.candidate_test_commands,
      {
        command: "npm test",
        evidence: "package.json",
        requires_confirmation: true,
      },
    ],
  },
};

beforeEach(() => {
  window.sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("RepairWorkbench", () => {
  it("creates a workspace and uploads the selected source archive", async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/workspaces")) {
          return jsonResponse({
            id: "workspace-1",
            name: "sample",
            access_token: "capability-token",
          });
        }
        if (url.endsWith("/workspace-1/upload")) return jsonResponse(inventory);
        if (url.endsWith("/workspace-1/runs")) return jsonResponse([]);
        throw new Error(`Unexpected request: ${init?.method ?? "GET"} ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<RepairWorkbench />);

    fireEvent.change(screen.getByLabelText("Workspace name"), {
      target: { value: "sample" },
    });
    fireEvent.change(screen.getByLabelText(/Project ZIP/), {
      target: {
        files: [
          new File(["fixture"], "project.zip", { type: "application/zip" }),
        ],
      },
    });
    const uploadForm = screen.getByLabelText("Workspace name").closest("form");
    if (!uploadForm) throw new Error("Workspace upload form is missing.");
    fireEvent.submit(uploadForm);

    expect(await screen.findByText("SNAPSHOT LOCKED")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Download demo ZIP" }),
    ).toBeInTheDocument();
    expect(screen.getByText("python")).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(
      window.sessionStorage.getItem("patchpilot.workspace-session"),
    ).toContain("capability-token");
  });

  it("labels mock output and does not fabricate a patch or verification result", async () => {
    const requests: { url: string; init?: RequestInit }[] = [];
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push({ url, init });
        if (url.endsWith("/api/workspaces")) {
          return jsonResponse({
            id: "workspace-1",
            name: "sample",
            access_token: "capability-token",
          });
        }
        if (url.endsWith("/workspace-1/upload")) {
          return jsonResponse(inventoryWithConfirmableCommand);
        }
        if (url.endsWith("/workspace-1/runs") && init?.method === "POST") {
          return jsonResponse({
            id: "run-1",
            workspace_id: "workspace-1",
            status: "created",
            created_at: "2026-11-26T00:00:00Z",
            attempt_number: 1,
          });
        }
        if (url.endsWith("/run-1/pipeline")) {
          return jsonResponse({
            run_id: "run-1",
            status: "awaiting_review",
            provider_mode: "mock",
            stages: [
              {
                stage: "planner",
                status: "completed",
                output: { unified_diff: "" },
                error_code: null,
              },
            ],
          });
        }
        if (url.endsWith("/workspace-1/runs")) return jsonResponse([]);
        throw new Error(`Unexpected request: ${init?.method ?? "GET"} ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<RepairWorkbench />);

    fireEvent.change(screen.getByLabelText("Workspace name"), {
      target: { value: "sample" },
    });
    fireEvent.change(screen.getByLabelText(/Project ZIP/), {
      target: {
        files: [
          new File(["fixture"], "project.zip", { type: "application/zip" }),
        ],
      },
    });
    const uploadForm = screen.getByLabelText("Workspace name").closest("form");
    if (!uploadForm) throw new Error("Workspace upload form is missing.");
    fireEvent.submit(uploadForm);
    await screen.findByText("SNAPSHOT LOCKED");

    fireEvent.change(screen.getByLabelText("What is broken?"), {
      target: { value: "Input validation fails for empty values." },
    });
    fireEvent.change(screen.getByLabelText("Suggested test command"), {
      target: { value: "package.json" },
    });
    const createRunButton = screen.getByRole("button", {
      name: "Create repair run",
    });
    expect(createRunButton).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(createRunButton).toBeEnabled();
    fireEvent.click(createRunButton);

    expect(
      await screen.findByText(
        /The active mock provider intentionally proposes no patch/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("awaiting_review")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Approve patch" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("VERIFIED")).not.toBeInTheDocument();
    const submittedRun = requests.find(
      (request) =>
        request.url.endsWith("/workspace-1/runs") &&
        request.init?.method === "POST",
    );
    expect(submittedRun?.init?.body).toContain('"test_command":"npm test"');
    expect(submittedRun?.init?.body).toContain('"test_command_confirmed":true');
  });

  it("runs the pipeline for a new retry attempt", async () => {
    window.sessionStorage.setItem(
      "patchpilot.workspace-session",
      JSON.stringify({
        id: "workspace-1",
        name: "sample",
        accessToken: "capability-token",
      }),
    );
    const oldRun = {
      id: "run-old",
      status: "failed",
      created_at: "2026-11-26T00:00:00Z",
      attempt_number: 1,
      retry_of_run_id: null,
      issue_text: "The test fails.",
      proof_card_available: true,
      verdict: "FAILED",
    };
    const requests: string[] = [];
    let historyReads = 0;
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push(`${init?.method ?? "GET"} ${url}`);
        if (url.endsWith("/api/workspaces/workspace-1")) {
          return jsonResponse(inventory);
        }
        if (url.endsWith("/workspace-1/runs")) {
          historyReads += 1;
          return jsonResponse(historyReads === 1 ? [oldRun] : [oldRun]);
        }
        if (url.endsWith("/runs/run-old/retry")) {
          return jsonResponse({
            ...oldRun,
            id: "run-new",
            status: "created",
            attempt_number: 2,
            retry_of_run_id: "run-old",
            proof_card_available: false,
            verdict: null,
          });
        }
        if (url.endsWith("/runs/run-new/pipeline")) {
          return jsonResponse({
            status: "awaiting_review",
            stages: [
              {
                stage: "planner",
                status: "completed",
                output: { unified_diff: "" },
                error_code: null,
              },
            ],
          });
        }
        throw new Error(`Unexpected request: ${init?.method ?? "GET"} ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<RepairWorkbench />);

    await screen.findByText("Attempt 1 · failed · FAILED");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByText(
        "Attempt 2 completed with the active non-actionable mock provider.",
      ),
    ).toBeInTheDocument();
    expect(requests).toContain(
      "POST http://localhost:8000/api/workspaces/workspace-1/runs/run-new/pipeline",
    );
  });
});
