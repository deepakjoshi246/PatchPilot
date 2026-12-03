"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const storageKey = "patchpilot.workspace-session";

type WorkspaceSession = {
  id: string;
  name: string;
  accessToken: string;
};

type Inventory = {
  files: { path: string; size: number }[];
  project_inventory: {
    detected_stacks: string[];
    package_managers: string[];
    unsupported: boolean;
    candidate_test_commands: TestCommand[];
  };
};

type TestCommand = {
  command: string;
  evidence: string;
  requires_confirmation: boolean;
};

type RepairRun = {
  id: string;
  status: string;
  created_at: string;
  attempt_number: number;
  retry_of_run_id: string | null;
  issue_text: string;
  proof_card_available: boolean;
  verdict?: string | null;
};

type PipelineStage = {
  stage: string;
  status: string;
  output: Record<string, unknown> | null;
  error_code: string | null;
};

type PatchProposal = {
  id: string;
  unified_diff: string;
  approval_status: string;
  validation_status: string;
  risk_flags: { category: string; severity: string; detail: string }[];
};

type ProofCardData = {
  verdict: "VERIFIED" | "FAILED" | "NEEDS_REVIEW";
  reasons: string[];
  provider_mode: string;
  checks: {
    phase: string;
    status: string;
    command: string | null;
    exit_code: number | null;
    duration_ms: number | null;
    output: string;
  }[];
  snapshot_hash: string | null;
  patch_hash: string | null;
  report_hash: string;
  manifest_hash: string;
  policy_version: string;
  report_schema_version: string;
  limitations: string[];
};

type ApiError = Error & { status?: number };

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  token?: string,
): Promise<T> {
  const headers = new Headers(init?.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body: unknown = await response.json();
      if (
        typeof body === "object" &&
        body !== null &&
        "detail" in body &&
        typeof body.detail === "object" &&
        body.detail !== null &&
        "code" in body.detail &&
        typeof body.detail.code === "string"
      ) {
        detail = body.detail.code;
      }
    } catch {
      detail = `Request failed (${response.status})`;
    }
    const error = new Error(detail) as ApiError;
    error.status = response.status;
    throw error;
  }
  return (await response.json()) as T;
}

function isWorkspaceSession(value: unknown): value is WorkspaceSession {
  return (
    typeof value === "object" &&
    value !== null &&
    "id" in value &&
    typeof value.id === "string" &&
    "name" in value &&
    typeof value.name === "string" &&
    "accessToken" in value &&
    typeof value.accessToken === "string"
  );
}

export default function RepairWorkbench() {
  const [workspace, setWorkspace] = useState<WorkspaceSession | null>(null);
  const [workspaceName, setWorkspaceName] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [inventory, setInventory] = useState<Inventory | null>(null);
  const [issueText, setIssueText] = useState("");
  const [stackTrace, setStackTrace] = useState("");
  const [selectedCommandEvidence, setSelectedCommandEvidence] = useState("");
  const [commandConfirmed, setCommandConfirmed] = useState(false);
  const [run, setRun] = useState<RepairRun | null>(null);
  const [stages, setStages] = useState<PipelineStage[]>([]);
  const [proposal, setProposal] = useState<PatchProposal | null>(null);
  const [proofCard, setProofCard] = useState<ProofCardData | null>(null);
  const [history, setHistory] = useState<RepairRun[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [notice, setNotice] = useState("");

  const workspacePath = useMemo(
    () => (workspace ? `/api/workspaces/${workspace.id}` : ""),
    [workspace],
  );
  const selectedCommand =
    inventory?.project_inventory.candidate_test_commands.find(
      (candidate) => candidate.evidence === selectedCommandEvidence,
    );

  useEffect(() => {
    const savedSession = window.sessionStorage.getItem(storageKey);
    if (!savedSession) return;
    const timer = window.setTimeout(() => {
      try {
        const parsed: unknown = JSON.parse(savedSession);
        if (!isWorkspaceSession(parsed)) {
          throw new Error("Stored workspace session has an invalid shape.");
        }
        setWorkspace(parsed);
        setWorkspaceName(parsed.name);
        requestJson<Inventory>(
          `/api/workspaces/${parsed.id}`,
          undefined,
          parsed.accessToken,
        )
          .then(async (details) => {
            setInventory(details);
            const runs = await requestJson<RepairRun[]>(
              `/api/workspaces/${parsed.id}/runs`,
              undefined,
              parsed.accessToken,
            );
            setHistory(runs);
          })
          .catch((loadError: unknown) => {
            setErrorMessage(
              loadError instanceof Error
                ? loadError.message
                : "Could not restore the workspace inventory.",
            );
          });
      } catch {
        window.sessionStorage.removeItem(storageKey);
        setErrorMessage(
          "The saved workspace session is invalid. Create a new workspace to continue.",
        );
      }
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  const refreshHistory = useCallback(async () => {
    if (!workspace || !workspacePath) return;
    const runs = await requestJson<RepairRun[]>(
      `${workspacePath}/runs`,
      undefined,
      workspace.accessToken,
    );
    setHistory(runs);
  }, [workspace, workspacePath]);

  async function createWorkspace(): Promise<WorkspaceSession> {
    const created = await requestJson<{
      id: string;
      name: string;
      access_token: string;
    }>("/api/workspaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: workspaceName }),
    });
    const session = {
      id: created.id,
      name: created.name,
      accessToken: created.access_token,
    };
    window.sessionStorage.setItem(storageKey, JSON.stringify(session));
    setWorkspace(session);
    return session;
  }

  async function uploadArchive(
    activeWorkspace: WorkspaceSession,
    file: File,
  ): Promise<void> {
    const result = await requestJson<Inventory>(
      `/api/workspaces/${activeWorkspace.id}/upload`,
      {
        method: "POST",
        headers: { "Content-Type": "application/zip" },
        body: file,
      },
      activeWorkspace.accessToken,
    );
    setInventory(result);
    setNotice("Source snapshot is uploaded and locked against replacement.");
    const runs = await requestJson<RepairRun[]>(
      `/api/workspaces/${activeWorkspace.id}/runs`,
      undefined,
      activeWorkspace.accessToken,
    );
    setHistory(runs);
  }

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setErrorMessage("");
    setNotice("");
    try {
      if (!selectedFile) throw new Error("Choose a ZIP archive to upload.");
      const activeWorkspace = workspace ?? (await createWorkspace());
      if (!workspace) await uploadArchive(activeWorkspace, selectedFile);
      else await uploadArchive(workspace, selectedFile);
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Workspace upload failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function startRepair(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!workspace || !workspacePath) return;
    setBusy(true);
    setErrorMessage("");
    setNotice("");
    setStages([]);
    setProposal(null);
    setProofCard(null);
    try {
      const createdRun = await requestJson<{
        id: string;
        workspace_id: string;
        status: string;
        created_at: string;
        attempt_number: number;
      }>(
        `${workspacePath}/runs`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            issue_text: issueText,
            stack_trace: stackTrace || null,
            test_command: selectedCommand?.command,
            test_command_evidence: selectedCommand?.evidence,
            test_command_confirmed: commandConfirmed,
          }),
        },
        workspace.accessToken,
      );
      const newRun: RepairRun = {
        ...createdRun,
        retry_of_run_id: null,
        issue_text: issueText,
        proof_card_available: false,
      };
      setRun(newRun);
      try {
        const pipeline = await requestJson<{
          run_id: string;
          status: string;
          provider_mode: string;
          stages: PipelineStage[];
        }>(
          `${workspacePath}/runs/${createdRun.id}/pipeline`,
          { method: "POST" },
          workspace.accessToken,
        );
        setStages(pipeline.stages);
        newRun.status = pipeline.status;
        setRun({ ...newRun });
        const planner = pipeline.stages.find(
          (stage) => stage.stage === "planner",
        );
        const proposedDiff = planner?.output?.unified_diff;
        if (typeof proposedDiff === "string" && proposedDiff.trim()) {
          const createdProposal = await requestJson<PatchProposal>(
            `${workspacePath}/runs/${createdRun.id}/patch`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ unified_diff: proposedDiff }),
            },
            workspace.accessToken,
          );
          setProposal(createdProposal);
        } else {
          setNotice(
            "The active mock provider intentionally proposes no patch. No approval or test execution is available for this run.",
          );
        }
      } catch (pipelineError) {
        const message =
          pipelineError instanceof Error
            ? pipelineError.message
            : "The repair pipeline failed.";
        setErrorMessage(message);
      }
      await refreshHistory();
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Could not start this repair.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function reviewPatch(action: "approve" | "reject") {
    if (!workspace || !run || !workspacePath) return;
    setBusy(true);
    setErrorMessage("");
    try {
      const result = await requestJson<{ status: string; action: string }>(
        `${workspacePath}/runs/${run.id}/${action}`,
        { method: "POST" },
        workspace.accessToken,
      );
      setRun({ ...run, status: result.status });
      setNotice(
        action === "approve"
          ? "Approval recorded. Tests remain disabled until an isolated runner is available."
          : "Patch rejection recorded.",
      );
      if (action === "reject") await loadProofCard(run.id);
      await refreshHistory();
    } catch (error) {
      setErrorMessage(
        error instanceof Error
          ? error.message
          : `Could not ${action} this patch.`,
      );
    } finally {
      setBusy(false);
    }
  }

  async function loadProofCard(runId: string) {
    if (!workspace || !workspacePath) return;
    const report = await requestJson<ProofCardData>(
      `${workspacePath}/runs/${runId}/proof-card`,
      undefined,
      workspace.accessToken,
    );
    setProofCard(report);
  }

  async function retryRun(runId: string) {
    if (!workspace || !workspacePath) return;
    setBusy(true);
    setErrorMessage("");
    try {
      const retried = await requestJson<RepairRun>(
        `${workspacePath}/runs/${runId}/retry`,
        { method: "POST" },
        workspace.accessToken,
      );
      setRun(retried);
      setStages([]);
      setProposal(null);
      setProofCard(null);
      const pipeline = await requestJson<{
        status: string;
        stages: PipelineStage[];
      }>(
        `${workspacePath}/runs/${retried.id}/pipeline`,
        { method: "POST" },
        workspace.accessToken,
      );
      setStages(pipeline.stages);
      setRun({ ...retried, status: pipeline.status });
      const planner = pipeline.stages.find(
        (stage) => stage.stage === "planner",
      );
      const proposedDiff = planner?.output?.unified_diff;
      if (typeof proposedDiff === "string" && proposedDiff.trim()) {
        const createdProposal = await requestJson<PatchProposal>(
          `${workspacePath}/runs/${retried.id}/patch`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ unified_diff: proposedDiff }),
          },
          workspace.accessToken,
        );
        setProposal(createdProposal);
      } else {
        setNotice(
          `Attempt ${retried.attempt_number} completed with the active non-actionable mock provider.`,
        );
      }
      await refreshHistory();
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Could not retry this repair.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function downloadArtifact(name: string) {
    if (!workspace || !run || !workspacePath) return;
    setErrorMessage("");
    try {
      const response = await fetch(
        `${apiBaseUrl}${workspacePath}/runs/${run.id}/artifacts/${name}`,
        {
          headers: { Authorization: `Bearer ${workspace.accessToken}` },
          cache: "no-store",
        },
      );
      if (!response.ok)
        throw new Error(`Artifact unavailable (${response.status}).`);
      const objectUrl = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = name;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Artifact download failed.",
      );
    }
  }

  async function downloadDemoFixture() {
    setErrorMessage("");
    try {
      const response = await fetch(`${apiBaseUrl}/api/demo/fixture.zip`, {
        cache: "no-store",
      });
      if (!response.ok)
        throw new Error(`Demo fixture unavailable (${response.status}).`);
      const objectUrl = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = "patchpilot-demo.zip";
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
    } catch (error) {
      setErrorMessage(
        error instanceof Error
          ? error.message
          : "Demo fixture download failed.",
      );
    }
  }

  return (
    <div className="workbench">
      <div className="workbench-heading">
        <div>
          <p className="eyebrow">LIVE WORKSPACE FLOW</p>
          <h3>Bring a project and describe the failure.</h3>
        </div>
        <div className="review-actions">
          <button
            className="secondary-button"
            disabled={busy}
            onClick={downloadDemoFixture}
            type="button"
          >
            Download demo ZIP
          </button>
          <span className="mock-badge">MOCK PROVIDER · NON-ACTIONABLE</span>
        </div>
      </div>

      {errorMessage && (
        <p className="workbench-message workbench-error" role="alert">
          {errorMessage}
        </p>
      )}
      {notice && (
        <p className="workbench-message workbench-notice" role="status">
          {notice}
        </p>
      )}

      {!inventory ? (
        <form className="workbench-form" onSubmit={handleUpload}>
          <label className="workbench-field">
            Workspace name
            <input
              maxLength={100}
              onChange={(event) => setWorkspaceName(event.target.value)}
              required
              value={workspaceName}
            />
          </label>
          <label className="workbench-field">
            Project ZIP
            <input
              accept=".zip,application/zip"
              onChange={(event) =>
                setSelectedFile(event.currentTarget.files?.[0] ?? null)
              }
              required
              type="file"
            />
            <span className="field-help">
              Up to 25 MiB. Source is immutable after upload.
            </span>
          </label>
          <button className="button" disabled={busy} type="submit">
            {busy
              ? "Uploading project…"
              : workspace
                ? "Retry ZIP upload"
                : "Create workspace and upload"}
          </button>
        </form>
      ) : (
        <section aria-labelledby="inventory-title" className="inventory-panel">
          <div className="inventory-heading">
            <div>
              <p className="field-label">WORKSPACE</p>
              <h4 id="inventory-title">{workspace?.name}</h4>
            </div>
            <span className="status-tag">SNAPSHOT LOCKED</span>
          </div>
          <div className="inventory-facts">
            <p>
              <strong>Detected:</strong>{" "}
              {inventory.project_inventory.detected_stacks.join(", ") ||
                "Unknown"}
            </p>
            <p>
              <strong>Package managers:</strong>{" "}
              {inventory.project_inventory.package_managers.join(", ") ||
                "None detected"}
            </p>
            <p>
              <strong>Files:</strong> {inventory.files.length}
            </p>
          </div>
          {inventory.project_inventory.candidate_test_commands.length > 0 ? (
            <ul className="command-list">
              {inventory.project_inventory.candidate_test_commands.map(
                (item) => (
                  <li key={`${item.command}:${item.evidence}`}>
                    <code>{item.command}</code>
                    <span>evidence: {item.evidence}</span>
                    {item.requires_confirmation && (
                      <span className="confirmation-tag">
                        requires confirmation
                      </span>
                    )}
                  </li>
                ),
              )}
            </ul>
          ) : (
            <p className="field-help">
              No supported test command was detected. PatchPilot will not guess
              one.
            </p>
          )}
          {inventory.project_inventory.unsupported && (
            <p className="workbench-message workbench-warning">
              This project stack is not supported by the current detector.
            </p>
          )}
        </section>
      )}

      {inventory && (
        <div className="workbench-columns">
          <section aria-labelledby="repair-title" className="workbench-panel">
            <h4 id="repair-title">New repair</h4>
            <form className="workbench-form" onSubmit={startRepair}>
              <label className="workbench-field">
                What is broken?
                <textarea
                  maxLength={20_000}
                  onChange={(event) => setIssueText(event.target.value)}
                  required
                  rows={4}
                  value={issueText}
                />
              </label>
              <label className="workbench-field">
                Stack trace (optional)
                <textarea
                  maxLength={20_000}
                  onChange={(event) => setStackTrace(event.target.value)}
                  rows={3}
                  value={stackTrace}
                />
              </label>
              <label className="workbench-field">
                Suggested test command
                <select
                  onChange={(event) => {
                    setSelectedCommandEvidence(event.target.value);
                    setCommandConfirmed(false);
                  }}
                  value={selectedCommandEvidence}
                >
                  <option value="">No test command selected</option>
                  {inventory.project_inventory.candidate_test_commands.map(
                    (candidate) => (
                      <option
                        key={candidate.evidence}
                        value={candidate.evidence}
                      >
                        {candidate.command} ({candidate.evidence})
                      </option>
                    ),
                  )}
                </select>
              </label>
              {selectedCommand?.requires_confirmation && (
                <label className="confirmation-control">
                  <input
                    checked={commandConfirmed}
                    onChange={(event) =>
                      setCommandConfirmed(event.target.checked)
                    }
                    type="checkbox"
                  />
                  <span>
                    Confirm this suggested command may run only after patch
                    approval inside the isolated runner.
                  </span>
                </label>
              )}
              <button
                className="button"
                disabled={
                  busy ||
                  (selectedCommand?.requires_confirmation === true &&
                    !commandConfirmed)
                }
                type="submit"
              >
                {busy ? "Starting repair…" : "Create repair run"}
              </button>
            </form>
          </section>

          <section aria-labelledby="timeline-title" className="workbench-panel">
            <h4 id="timeline-title">Repair timeline</h4>
            {run ? (
              <>
                <p className="field-help">
                  Run {run.id} · attempt {run.attempt_number} · status{" "}
                  <strong>{run.status}</strong>
                </p>
                <ol className="timeline-list">
                  {stages.map((stage) => (
                    <li key={stage.stage}>
                      <span className="stage-state">{stage.status}</span>
                      <span className="timeline-stage-name">{stage.stage}</span>
                      {stage.error_code && <code>{stage.error_code}</code>}
                    </li>
                  ))}
                </ol>
                {proposal && (
                  <div className="patch-review">
                    <h5>Proposed patch</h5>
                    <pre>{proposal.unified_diff}</pre>
                    {proposal.risk_flags.map((flag) => (
                      <p
                        className="workbench-message workbench-warning"
                        key={flag.category}
                      >
                        {flag.severity}: {flag.detail}
                      </p>
                    ))}
                    <div className="review-actions">
                      <button
                        className="button"
                        disabled={busy}
                        onClick={() => reviewPatch("approve")}
                        type="button"
                      >
                        Approve patch
                      </button>
                      <button
                        className="secondary-button"
                        disabled={busy}
                        onClick={() => reviewPatch("reject")}
                        type="button"
                      >
                        Reject patch
                      </button>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <p className="field-help">
                Pipeline output and backend status will appear here after you
                start a run.
              </p>
            )}
          </section>
        </div>
      )}

      {proofCard && (
        <section
          aria-labelledby="proof-card-title"
          className="workbench-panel proof-result"
        >
          <div className="inventory-heading">
            <div>
              <p className="field-label">
                PERSISTED PROOF CARD · {proofCard.provider_mode}
              </p>
              <h4 id="proof-card-title">{proofCard.verdict}</h4>
            </div>
            <span className="status-tag">
              POLICY {proofCard.policy_version}
            </span>
          </div>
          <ul className="reasons-list">
            {proofCard.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          <div className="check-grid">
            {proofCard.checks.map((check) => (
              <div className="check-card" key={check.phase}>
                <strong>{check.phase}</strong>
                <span>{check.status}</span>
                <code>exit {check.exit_code ?? "not recorded"}</code>
                {check.command && <code>{check.command}</code>}
                {check.output && <pre>{check.output}</pre>}
              </div>
            ))}
          </div>
          <div className="hash-list">
            <p>
              Snapshot: <code>{proofCard.snapshot_hash ?? "missing"}</code>
            </p>
            <p>
              Patch: <code>{proofCard.patch_hash ?? "missing"}</code>
            </p>
            <p>
              Report: <code>{proofCard.report_hash}</code>
            </p>
            <p>
              Manifest: <code>{proofCard.manifest_hash}</code>
            </p>
            <p>
              Schema: <code>{proofCard.report_schema_version}</code>
            </p>
          </div>
          {proofCard.limitations.map((limitation) => (
            <p className="workbench-message workbench-warning" key={limitation}>
              {limitation}
            </p>
          ))}
          <div className="review-actions">
            <button
              className="secondary-button"
              onClick={() => downloadArtifact("report.json")}
              type="button"
            >
              Download report JSON
            </button>
            <button
              className="secondary-button"
              onClick={() => downloadArtifact("manifest.json")}
              type="button"
            >
              Download evidence manifest
            </button>
          </div>
        </section>
      )}

      {inventory && (
        <section
          aria-labelledby="history-title"
          className="workbench-panel history-panel"
        >
          <div className="inventory-heading">
            <h4 id="history-title">Repair history</h4>
            <button
              className="secondary-button"
              disabled={busy}
              onClick={() =>
                refreshHistory().catch((loadError: unknown) => {
                  setErrorMessage(
                    loadError instanceof Error
                      ? loadError.message
                      : "History load failed.",
                  );
                })
              }
              type="button"
            >
              Refresh
            </button>
          </div>
          {history.length === 0 ? (
            <p className="field-help">No repair runs yet.</p>
          ) : (
            <ul className="history-list">
              {history.map((item) => (
                <li key={item.id}>
                  <span>
                    Attempt {item.attempt_number} · {item.status}
                    {item.verdict && ` · ${item.verdict}`}
                  </span>
                  <time dateTime={item.created_at}>
                    {new Date(item.created_at).toLocaleString()}
                  </time>
                  {item.proof_card_available && (
                    <button
                      className="text-button"
                      onClick={() =>
                        loadProofCard(item.id).catch((loadError: unknown) => {
                          setErrorMessage(
                            loadError instanceof Error
                              ? loadError.message
                              : "Proof Card load failed.",
                          );
                        })
                      }
                      type="button"
                    >
                      View Proof Card
                    </button>
                  )}
                  {["failed", "needs_review", "rejected", "verified"].includes(
                    item.status,
                  ) && (
                    <button
                      className="text-button"
                      disabled={busy}
                      onClick={() => retryRun(item.id)}
                      type="button"
                    >
                      Retry
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      <p className="workbench-footnote">
        The mock provider does not analyze your code or propose a usable patch.
        Project code is not executed; no host fallback is available.
      </p>
    </div>
  );
}
