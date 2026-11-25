"use client";

import { useEffect, useState } from "react";

type ApiState = "checking" | "online" | "offline";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export default function ApiStatus() {
  const [state, setState] = useState<ApiState>("checking");

  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 3000);

    fetch(`${apiBaseUrl}/api/health`, {
      signal: controller.signal,
      cache: "no-store",
    })
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Health endpoint returned ${response.status}`);
        }
        return response.json() as Promise<{
          status?: string;
          database?: string;
        }>;
      })
      .then((health) => {
        setState(
          health.status === "ok" && health.database === "ok"
            ? "online"
            : "offline",
        );
      })
      .catch(() => setState("offline"))
      .finally(() => window.clearTimeout(timeout));

    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, []);

  const label = {
    checking: "Checking API",
    online: "API online",
    offline: "API offline",
  }[state];

  return (
    <span aria-live="polite" className={`api-status api-status-${state}`}>
      <span aria-hidden="true" className="api-status-dot" />
      {label}
    </span>
  );
}
