let currentConversationId = null;

// Tab navigation
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const tab = btn.dataset.tab;
    document.getElementById(`tab-${tab}`).classList.add("active");

    if (tab === "documents") loadDocuments();
    if (tab === "approvals") loadApprovals();
    if (tab === "ops") loadOperations();
  });
});

// Health status
async function checkHealth() {
  const dot = document.getElementById("health-dot");
  const label = document.getElementById("health-label");
  try {
    const res = await fetch("/health/ready");
    if (res.ok) {
      dot.className = "status-dot ok";
      label.textContent = "System ready";
    } else {
      dot.className = "status-dot err";
      label.textContent = "Dependencies unavailable";
    }
  } catch {
    dot.className = "status-dot err";
    label.textContent = "Offline";
  }
}

// Chat
const chatFeed = document.getElementById("chat-feed");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");
const convPill = document.getElementById("conv-pill");

document.getElementById("new-chat-btn").addEventListener("click", () => {
  currentConversationId = null;
  convPill.textContent = "New session";
  chatFeed.innerHTML =
    '<div class="empty-state">Ask a question about your uploaded organizational documents, or test guardrails and HITL review.</div>';
});

function appendMessage(role, content, extra = {}) {
  const empty = chatFeed.querySelector(".empty-state");
  if (empty) empty.remove();

  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = content;

  if (role === "assistant") {
    const meta = document.createElement("div");
    meta.className = "msg-meta";

    if (extra.sources && extra.sources.length > 0) {
      const srcLine = document.createElement("div");
      const names = [...new Set(extra.sources.map((s) => s.filename))];
      srcLine.textContent = `Sources: ${names.join(", ")}`;
      meta.appendChild(srcLine);
    }

    if (extra.guardrail_status && extra.guardrail_status !== "passed") {
      const guardLine = document.createElement("div");
      guardLine.textContent = `Status: ${extra.guardrail_status}`;
      meta.appendChild(guardLine);
    }

    if (extra.message_id) {
      const fbRow = document.createElement("div");
      fbRow.className = "feedback-row";
      fbRow.innerHTML = `
        <span>Helpful?</span>
        <button class="btn btn-secondary" data-rate="1">Yes</button>
        <button class="btn btn-secondary" data-rate="-1">No</button>
      `;
      fbRow.querySelectorAll("button").forEach((b) => {
        b.addEventListener("click", async () => {
          await fetch("/api/feedback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              message_id: extra.message_id,
              conversation_id: currentConversationId,
              rating: Number(b.dataset.rate),
            }),
          });
          fbRow.textContent = "Feedback recorded.";
        });
      });
      meta.appendChild(fbRow);
    }

    if (meta.children.length > 0) div.appendChild(meta);
  }

  chatFeed.appendChild(div);
  chatFeed.scrollTop = chatFeed.scrollHeight;
}

chatForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = chatInput.value.trim();
  if (!question) return;

  appendMessage("user", question);
  chatInput.value = "";
  const sendBtn = document.getElementById("send-btn");
  sendBtn.disabled = true;

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        conversation_id: currentConversationId,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      appendMessage("assistant", `Error: ${data.detail || "Request failed"}`);
    } else {
      currentConversationId = data.conversation_id;
      convPill.textContent = `Session: ${currentConversationId.slice(0, 8)}`;
      appendMessage("assistant", data.answer, data);
    }
  } catch (err) {
    appendMessage("assistant", `Network error: ${err.message}`);
  } finally {
    sendBtn.disabled = false;
  }
});

// Documents
async function loadDocuments() {
  const tbody = document.getElementById("docs-tbody");
  tbody.innerHTML = '<tr><td colspan="4">Loading...</td></tr>';
  try {
    const res = await fetch("/api/documents");
    const data = await res.json();
    if (!data.documents || data.documents.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4">No documents uploaded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = data.documents
      .map(
        (d) => `
        <tr>
          <td>${d.filename}</td>
          <td>${d.status}</td>
          <td>${d.chunk_count}</td>
          <td>${new Date(d.created_at).toLocaleString()}</td>
        </tr>`
      )
      .join("");
  } catch {
    tbody.innerHTML = '<tr><td colspan="4">Failed to load documents.</td></tr>';
  }
}

document.getElementById("refresh-docs-btn").addEventListener("click", loadDocuments);

document.getElementById("upload-btn").addEventListener("click", async () => {
  const fileInput = document.getElementById("file-input");
  const statusEl = document.getElementById("upload-status");
  const file = fileInput.files[0];
  if (!file) {
    statusEl.textContent = "Select a file first.";
    return;
  }

  statusEl.textContent = "Requesting presigned S3 URL...";
  try {
    const reqRes = await fetch("/api/documents/uploads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: file.name,
        content_type: file.type || "application/octet-stream",
      }),
    });
    const reqData = await reqRes.json();
    if (!reqRes.ok) throw new Error(reqData.detail || "Upload request failed");

    statusEl.textContent = "Uploading directly to S3...";
    const s3Res = await fetch(reqData.upload_url, {
      method: "PUT",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: file,
    });
    if (!s3Res.ok) throw new Error(`S3 upload failed (${s3Res.status})`);

    statusEl.textContent = "Indexing chunks into OpenSearch...";
    const compRes = await fetch("/api/documents/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document_id: reqData.document.id }),
    });
    const compData = await compRes.json();
    if (!compRes.ok) throw new Error(compData.detail || "Ingestion failed");

    statusEl.textContent = `Indexed ${compData.document.chunk_count} chunks.`;
    fileInput.value = "";
    loadDocuments();
  } catch (err) {
    statusEl.textContent = `Error: ${err.message}`;
  }
});

// Approvals
async function loadApprovals() {
  const container = document.getElementById("approvals-list");
  container.innerHTML = "Loading...";
  try {
    const res = await fetch("/api/approvals");
    const data = await res.json();
    if (!data.approvals || data.approvals.length === 0) {
      container.innerHTML = '<div class="card">No approval requests recorded.</div>';
      return;
    }
    container.innerHTML = "";
    data.approvals.forEach((a) => {
      const card = document.createElement("div");
      card.className = "approval-card";
      card.innerHTML = `
        <div>
          <strong>${a.action_type}</strong> · <span class="pill">${a.status}</span>
          <p style="margin-top:6px;font-size:14px;">${a.request_text}</p>
          <p style="margin-top:4px;font-size:12px;color:var(--muted);">${a.reason}</p>
        </div>
        <div style="display:flex;gap:8px;">
          ${
            a.status === "pending"
              ? `<button class="btn btn-success" data-decision="approved">Approve</button>
                 <button class="btn btn-danger" data-decision="rejected">Reject</button>`
              : `<span style="font-size:12px;color:var(--muted);">Decided by ${a.decided_by || "reviewer"}</span>`
          }
        </div>
      `;
      card.querySelectorAll("button[data-decision]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await fetch(`/api/approvals/${a.id}/decision`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision: btn.dataset.decision }),
          });
          loadApprovals();
        });
      });
      container.appendChild(card);
    });
  } catch {
    container.innerHTML = '<div class="card">Failed to load approvals.</div>';
  }
}

document.getElementById("refresh-approvals-btn").addEventListener("click", loadApprovals);

// Operations & Guardrails
async function loadOperations() {
  const metricsGrid = document.getElementById("metrics-grid");
  const guardList = document.getElementById("guardrails-list");
  const auditList = document.getElementById("audit-list");

  try {
    const [mRes, gRes] = await Promise.all([
      fetch("/api/admin/metrics"),
      fetch("/api/admin/guardrails"),
    ]);
    const metrics = await mRes.json();
    const guardrails = await gRes.json();

    const boxes = [
      ["Documents", metrics.documents_total],
      ["Indexed", metrics.documents_indexed],
      ["Conversations", metrics.conversations_total],
      ["Messages", metrics.messages_total],
      ["Pending Approvals", metrics.approvals_pending],
      ["Guardrails Blocked", (guardrails.summary && guardrails.summary.triggered_count) || 0],
    ];
    metricsGrid.innerHTML = boxes
      .map(
        ([label, val]) => `
        <div class="metric-box">
          <div class="label">${label}</div>
          <div class="value">${val ?? 0}</div>
        </div>`
      )
      .join("");

    guardList.innerHTML = (guardrails.recent_events || [])
      .map(
        (e) => `
        <div class="event-item">
          <strong>${e.direction.toUpperCase()}</strong> · ${e.rule_name} · ${
            e.triggered ? "BLOCKED" : "PASSED"
          }
        </div>`
      )
      .join("") || '<div class="event-item">No guardrail events yet.</div>';

    auditList.innerHTML = (metrics.recent_audit_logs || [])
      .map(
        (a) => `
        <div class="event-item">
          <strong>${a.event_type}</strong> · ${a.actor}
        </div>`
      )
      .join("") || '<div class="event-item">No audit logs yet.</div>';
  } catch {
    metricsGrid.innerHTML = '<div class="card">Failed to load metrics.</div>';
  }
}

document.getElementById("refresh-ops-btn").addEventListener("click", loadOperations);

checkHealth();
