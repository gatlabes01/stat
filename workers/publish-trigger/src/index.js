/**
 * Cloudflare Cron -> GitHub repository_dispatch for publish-sequential only.
 * Skips dispatch when a sequential run is already queued or in progress.
 */
const EVENT_TYPE = "publish-sequential";
const WORKFLOW_PATH = ".github/workflows/publish-sequential.yml";

function ghHeaders(token) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "detailz-publish-trigger",
  };
}

async function getSequentialWorkflowId(token, repo) {
  const res = await fetch(`https://api.github.com/repos/${repo}/actions/workflows`, {
    headers: ghHeaders(token),
  });
  if (!res.ok) return null;
  const data = await res.json();
  const wf = (data.workflows || []).find((w) => w.path === WORKFLOW_PATH);
  return wf?.id ?? null;
}

/** True if publish-sequential is running or waiting in the Actions queue. */
async function sequentialPipelineBusy(token, repo) {
  const workflowId = await getSequentialWorkflowId(token, repo);
  if (!workflowId) return false;
  for (const status of ["in_progress", "queued", "pending", "waiting"]) {
    const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflowId}/runs?status=${status}&per_page=1`;
    const res = await fetch(url, { headers: ghHeaders(token) });
    if (!res.ok) continue;
    const data = await res.json();
    if ((data.total_count || 0) > 0) return true;
  }
  return false;
}

async function dispatch(eventType, token, repo) {
  const res = await fetch(`https://api.github.com/repos/${repo}/dispatches`, {
    method: "POST",
    headers: {
      ...ghHeaders(token),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ event_type: eventType }),
  });
  const body = res.ok ? "" : await res.text();
  return { eventType, status: res.status, body: body.slice(0, 500) };
}

async function runDispatches(env) {
  const token = (env.GITHUB_PAT || "").trim();
  if (!token) {
    console.error("GITHUB_PAT not set");
    return [{ error: "GITHUB_PAT not set" }];
  }
  const repo = (env.GITHUB_REPO || "gatlabes01/stat").trim();

  if (await sequentialPipelineBusy(token, repo)) {
    const skip = { skipped: true, reason: "publish-sequential already active or queued" };
    console.log(JSON.stringify(skip));
    return [skip];
  }

  const result = await dispatch(EVENT_TYPE, token, repo);
  console.log(JSON.stringify([result]));
  return [result];
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(runDispatches(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const token = (env.GITHUB_PAT || "").trim();
    const repo = (env.GITHUB_REPO || "gatlabes01/stat").trim();

    if (url.pathname === "/ping") {
      return new Response(
        JSON.stringify({
          ok: true,
          has_pat: Boolean(token),
          repo,
        }),
        { headers: { "content-type": "application/json" } },
      );
    }

    if (url.pathname === "/status" && token) {
      const busy = await sequentialPipelineBusy(token, repo);
      return new Response(
        JSON.stringify({ ok: true, repo, sequential_busy: busy }),
        { headers: { "content-type": "application/json" } },
      );
    }

    return new Response("detailz-publish-trigger (cron; GET /ping or /status)", { status: 404 });
  },
};
