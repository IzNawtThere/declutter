(() => {
  "use strict";

  const TOKEN =
    document.querySelector('meta[name="declutter-token"]')?.getAttribute("content") ||
    new URLSearchParams(window.location.search).get("token") ||
    "";

  const state = {
    report: null,
    config: null,
    health: null,
    license: null,
    history: [],
    selectedIds: new Set(),
    overrides: {},
    renameProposals: [],
    renameBlocked: [],
    renameSelectedIds: new Set(),
    renameOverrides: {},
    activeCategory: "all",
    activeTab: "triage",
    expandedRuns: new Set(),
  };

  // --- Utilities ---
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtSize(bytes) {
    let n = Number(bytes || 0);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i++;
    }
    return i === 0 ? `${Math.round(n)} B` : `${n.toFixed(1)} ${units[i]}`;
  }

  function fmtAge(days) {
    const d = Number(days || 0);
    if (d < 1 / 24) return `${Math.max(1, Math.round(d * 1440))}m`;
    if (d < 1) return `${Math.round(d * 24)}h`;
    if (d < 30) return `${Math.round(d)}d`;
    return `${(d / 30).toFixed(1)}mo`;
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    return new Date(ts * 1000).toLocaleString();
  }

  let toastTimer = null;
  function showToast(msg, isError = false) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.style.borderColor = isError ? "var(--danger)" : "var(--primary)";
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  async function api(path, options = {}) {
    const headers = {
      "X-Declutter-Token": TOKEN,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    };
    const res = await fetch(path, {
      ...options,
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  // --- Modal Helper ---
  const modalBackdrop = document.getElementById("modal-backdrop");
  const modalTitle = document.getElementById("modal-title");
  const modalBody = document.getElementById("modal-body");
  const modalFoot = document.getElementById("modal-foot");

  function openModal(title, bodyHtml, footButtons = []) {
    modalTitle.textContent = title;
    modalBody.innerHTML = bodyHtml;
    modalFoot.innerHTML = "";
    footButtons.forEach((btn) => {
      const b = document.createElement("button");
      b.className = `btn ${btn.cls || "secondary"}`;
      b.textContent = btn.label;
      b.addEventListener("click", btn.onClick);
      modalFoot.appendChild(b);
    });
    modalBackdrop.classList.remove("hidden");
  }

  function closeModal() {
    modalBackdrop.classList.add("hidden");
  }

  document.getElementById("modal-close").addEventListener("click", closeModal);
  modalBackdrop.addEventListener("click", (e) => {
    if (e.target === modalBackdrop) closeModal();
  });

  // --- Tab Navigation ---
  const TAB_TITLES = {
    triage: "Triage & Plan",
    rename: "Smart Rename & Auto-File",
    wins: "Duplicates & Big Wins",
    rules: "Rules Studio",
    automation: "Folders & Automation",
    history: "History & Undo",
  };

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    document.getElementById("page-title").textContent = TAB_TITLES[tab] || "Declutter";
    if (tab === "history") loadHistory();
  }

  document.querySelectorAll(".nav-item").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });

  // --- Data Loading ---
  async function loadAll() {
    try {
      const [health, config, report, hist, license] = await Promise.all([
        api("/api/health"),
        api("/api/config"),
        api("/api/scan"),
        api("/api/history"),
        api("/api/license"),
      ]);
      state.health = health;
      state.config = config;
      state.report = report;
      state.history = hist.runs || [];
      state.license = license;
      state.overrides = {};
      autoSelectSafeItems();
      renderAll();
    } catch (err) {
      showToast(`Load error: ${err.message}`, true);
    }
  }

  async function rescan() {
    document.getElementById("scan-status").textContent = "Scanning folders...";
    try {
      const [report, hist, license] = await Promise.all([
        api("/api/scan"),
        api("/api/history"),
        api("/api/license"),
      ]);
      state.report = report;
      state.history = hist.runs || [];
      state.license = license;
      state.overrides = {};
      autoSelectSafeItems();
      renderAll();
      showToast(`Scan finished in ${report.duration_ms} ms (${report.summary.total_items} items)`);
    } catch (err) {
      showToast(`Scan failed: ${err.message}`, true);
    }
  }

  async function loadHistory() {
    try {
      const hist = await api("/api/history");
      state.history = hist.runs || [];
      renderHistory();
      renderBadges();
    } catch (err) {
      showToast(`History load failed: ${err.message}`, true);
    }
  }

  function autoSelectSafeItems() {
    state.selectedIds.clear();
    if (!state.report) return;
    for (const it of state.report.items) {
      if (it.auto_apply && (it.action === "move" || it.action === "trash")) {
        state.selectedIds.add(it.id);
      }
    }
  }

  function effectiveAction(item) {
    return state.overrides[item.id] || item.action;
  }

  // --- Render Everything ---
  function renderAll() {
    renderWarnings();
    renderBadges();
    renderLicenseSummary();
    renderSmartRename();
    renderFolderSelect();
    renderTriage();
    renderWins();
    renderRules();
    renderAutomation();
    renderHistory();
  }

  function renderLicenseSummary() {
    const ent = state.license;
    if (!ent) return;
    const tierPill = document.getElementById("license-tier-pill");
    const quotaSub = document.getElementById("license-quota-sub");
    const badgeRename = document.getElementById("badge-rename");
    if (ent.is_pro) {
      tierPill.textContent = "Pro";
      tierPill.className = "pill success";
      quotaSub.textContent = `${ent.license?.key_masked || "Active"} · Unlimited Smart Rename`;
      badgeRename.textContent = "PRO";
      badgeRename.className = "pill success";
    } else {
      tierPill.textContent = "Free";
      tierPill.className = "pill";
      const rem = ent.smart_rename_remaining ?? 0;
      const lim = ent.smart_rename_free_limit ?? 10;
      quotaSub.textContent = `Core unlimited · ${rem}/${lim} free renames`;
      badgeRename.textContent = `${rem} free`;
      badgeRename.className = rem > 0 ? "pill info" : "pill warn";
    }

    const ks = ent.smart_rename_key || state.health?.smart_rename_key;
    const keyPill = document.getElementById("sr-key-pill");
    if (keyPill) {
      if (ks?.configured) {
        keyPill.textContent = `Claude Key: ${ks.masked} (${ks.source})`;
        keyPill.className = "pill success";
      } else {
        keyPill.textContent = "Key: Local Text Preview";
        keyPill.className = "pill";
      }
    }
  }

  function updateSmartRenameButtons() {
    const count = state.renameProposals.filter((p) => state.renameSelectedIds.has(p.proposal_id)).length;
    document.getElementById("sr-selected-count").textContent = String(count);
    document.getElementById("btn-sr-apply").disabled = count === 0;
    document.getElementById("btn-sr-dry-run").disabled = count === 0;
  }

  function renderSmartRename() {
    const tbody = document.getElementById("sr-tbody");
    const props = state.renameProposals || [];
    if (!props.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">Click <strong>Preview Messy Files</strong> to scan Downloads &amp; Desktop for unnamed scans, PDFs, and screenshots.</td></tr>`;
    } else {
      tbody.innerHTML = props
        .map((p) => {
          const checked = state.renameSelectedIds.has(p.proposal_id) ? "checked" : "";
          const curName = state.renameOverrides[p.proposal_id] ?? p.proposed_name;
          const destShort = (p.destination_dir || "").replace(/^\/Users\/[^/]+/, "~");
          return `<tr>
            <td class="col-check"><input type="checkbox" class="sr-check" data-id="${esc(p.proposal_id)}" ${checked} /></td>
            <td>
              <div class="file-name">${esc(p.original_name)}</div>
              <div class="file-meta">${esc(p.folder_name)} · ${fmtSize(p.size_bytes)} · ${esc(p.reason)}</div>
            </td>
            <td>
              <input type="text" class="sr-name-input" data-id="${esc(p.proposal_id)}" value="${esc(curName)}" />
            </td>
            <td>
              <div><strong>${esc(p.category)}</strong></div>
              <div class="dest-path">${esc(destShort)}</div>
            </td>
            <td><span class="pill ${p.provider === "claude_vision" ? "info" : ""}">${esc(p.provider)}</span></td>
            <td class="col-ops">
              <button class="icon-btn sr-ql" data-path="${esc(p.source_path)}" title="Quick Look">👁</button>
              <button class="icon-btn sr-rev" data-path="${esc(p.source_path)}" title="Reveal in Finder">↗</button>
            </td>
          </tr>`;
        })
        .join("");

      tbody.querySelectorAll(".sr-check").forEach((cb) => {
        cb.addEventListener("change", () => {
          if (cb.checked) state.renameSelectedIds.add(cb.dataset.id);
          else state.renameSelectedIds.delete(cb.dataset.id);
          updateSmartRenameButtons();
        });
      });

      tbody.querySelectorAll(".sr-name-input").forEach((inp) => {
        inp.addEventListener("input", () => {
          state.renameOverrides[inp.dataset.id] = inp.value;
        });
      });

      tbody.querySelectorAll(".sr-ql").forEach((b) => {
        b.addEventListener("click", () => api("/api/macos/quicklook", { method: "POST", body: { path: b.dataset.path } }));
      });
      tbody.querySelectorAll(".sr-rev").forEach((b) => {
        b.addEventListener("click", () => api("/api/macos/reveal", { method: "POST", body: { path: b.dataset.path } }));
      });
    }

    const blockedWrap = document.getElementById("sr-blocked-wrap");
    const blockedList = document.getElementById("sr-blocked-list");
    if (state.renameBlocked && state.renameBlocked.length) {
      blockedWrap.classList.remove("hidden");
      blockedList.innerHTML = state.renameBlocked
        .map(
          (b) => `<div class="sub-card"><div class="sub-card-head"><div class="sub-card-title">${esc(b.name)}</div><span class="pill shield">Protected</span></div><div class="sub-card-body">${esc(b.reason)}</div></div>`
        )
        .join("");
    } else {
      blockedWrap.classList.add("hidden");
    }

    updateSmartRenameButtons();
  }

  function openLicenseModal() {
    const ent = state.license || {};
    const lic = ent.license || {};
    const trust = ent.billing_trust || {};
    const rem = ent.smart_rename_remaining ?? 0;
    const lim = ent.smart_rename_free_limit ?? 10;

    openModal(
      "Declutter Pro License (Paddle MoR)",
      `<div class="form-stack">
        <div class="sub-card">
          <div class="sub-card-head">
            <div class="sub-card-title">Current Plan: ${ent.is_pro ? "Declutter Pro" : "Local Free Mode"}</div>
            <span class="pill ${ent.is_pro ? "success" : "info"}">${ent.is_pro ? esc(lic.status || "active") : `${rem}/${lim} free renames left`}</span>
          </div>
          <div class="sub-card-body">
            <div>Core Downloads/Desktop sorting, Trash Put Back, SHA-256 dedup, and SQLite undo are <strong>always free forever</strong>.</div>
            ${ent.is_pro ? `<div>Key: <span class="mono">${esc(lic.key_masked || "Active")}</span> · Plan: ${esc(lic.plan || "pro")}</div>` : "<div>Upgrade to Declutter Pro ($29/yr or $49 lifetime) for unlimited Smart Rename &amp; Auto-File.</div>"}
          </div>
        </div>
        <label class="field">
          <span>Paddle License Key</span>
          <input id="lic-key-input" type="text" placeholder="DPRO-XXXX-XXXX-XXXX-XXXX" />
        </label>
        <div class="sub-card">
          <div class="sub-card-title" style="margin-bottom:4px;">Billing &amp; Refund Guarantees</div>
          <div class="sub-card-body">
            <div>• Merchant of Record: <strong>${esc(trust.mor || "Paddle")}</strong> (handles global VAT/GST)</div>
            <div>• Statement descriptor: <span class="mono">${esc(trust.statement_descriptor || "PADDLE.NET* DECLUTTERPRO")}</span></div>
            <div>• ${trust.renewal_reminder_days || 5}-day advance email reminder before any annual renewal</div>
            <div>• ${trust.refund_window_days || 14}-day no-drama refund + 2-click self-serve cancellation</div>
          </div>
        </div>
      </div>`,
      [
        ...(ent.is_pro
          ? [
              {
                label: "Deactivate Mac",
                cls: "ghost",
                onClick: async () => {
                  try {
                    const res = await api("/api/license/deactivate", { method: "POST", body: {} });
                    state.license = res.entitlements;
                    renderLicenseSummary();
                    closeModal();
                    showToast("License deactivated — reverted to Local Free mode");
                  } catch (err) {
                    showToast(err.message, true);
                  }
                },
              },
            ]
          : []),
        { label: "Close", cls: "secondary", onClick: closeModal },
        {
          label: "Activate Key",
          cls: "primary",
          onClick: async () => {
            const key = document.getElementById("lic-key-input").value.trim();
            if (!key) return showToast("Enter a Paddle license key", true);
            try {
              const res = await api("/api/license/activate", { method: "POST", body: { license_key: key } });
              state.license = res.entitlements;
              renderLicenseSummary();
              closeModal();
              showToast("Declutter Pro license activated");
            } catch (err) {
              showToast(err.message, true);
            }
          },
        },
      ]
    );
  }

  function renderWarnings() {
    const banner = document.getElementById("warnings-banner");
    const warns = state.report?.warnings || [];
    if (!warns.length) {
      banner.classList.add("hidden");
      return;
    }
    banner.innerHTML = warns.map((w) => `<div>⚠ ${esc(w)}</div>`).join("");
    banner.classList.remove("hidden");
  }

  function renderBadges() {
    const s = state.report?.summary;
    if (s) {
      const actionable = (s.counts.move || 0) + (s.counts.trash || 0);
      document.getElementById("badge-triage").textContent = String(actionable);
      const winCount = (s.duplicate_groups_count || 0) + (s.version_chains_count || 0);
      document.getElementById("badge-wins").textContent = String(winCount);
    }
    if (state.config) {
      const enabledRules = state.config.rules.filter((r) => r.enabled).length;
      document.getElementById("badge-rules").textContent = `${enabledRules}/${state.config.rules.length}`;
    }
    const la = state.health?.launch_agent;
    const autoBadge = document.getElementById("badge-auto");
    if (la?.loaded) {
      autoBadge.textContent = state.config?.automation?.mode === "safe_auto" ? "AUTO" : "DRY";
      autoBadge.className = "pill success";
    } else {
      autoBadge.textContent = "OFF";
      autoBadge.className = "pill";
    }
    document.getElementById("badge-history").textContent = String(state.history.length);
  }

  function renderFolderSelect() {
    const sel = document.getElementById("filter-folder");
    const prev = sel.value;
    const folders = state.report?.folders_scanned || [];
    sel.innerHTML = `<option value="all">All Folders (${folders.length})</option>` +
      folders.map((f) => `<option value="${esc(f.id)}">${esc(f.name)} (${f.item_count})</option>`).join("");
    if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
  }

  function getFilteredItems() {
    const items = state.report?.items || [];
    const q = document.getElementById("search-input").value.trim().toLowerCase();
    const folderVal = document.getElementById("filter-folder").value;
    const actionVal = document.getElementById("filter-action").value;
    const sortBy = document.getElementById("sort-by").value;

    let filtered = items.filter((it) => {
      const act = effectiveAction(it);
      if (folderVal !== "all" && it.folder_id !== folderVal) return false;
      if (state.activeCategory !== "all" && it.category !== state.activeCategory) return false;
      if (actionVal === "actionable" && !(act === "move" || act === "trash")) return false;
      if (actionVal !== "all" && actionVal !== "actionable" && act !== actionVal) return false;
      if (q) {
        const hay = `${it.name} ${it.category} ${it.rule_name} ${it.reason} ${it.destination_path || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const actOrder = { trash: 0, move: 1, review: 2, keep: 3 };
    filtered.sort((a, b) => {
      if (sortBy === "size_desc") return b.size_bytes - a.size_bytes;
      if (sortBy === "age_desc") return b.age_days - a.age_days;
      if (sortBy === "name_asc") return a.name.localeCompare(b.name);
      return (actOrder[effectiveAction(a)] ?? 9) - (actOrder[effectiveAction(b)] ?? 9) || b.size_bytes - a.size_bytes;
    });

    return filtered;
  }

  function updateApplyButton() {
    const items = state.report?.items || [];
    let count = 0;
    for (const it of items) {
      if (!state.selectedIds.has(it.id)) continue;
      const act = effectiveAction(it);
      if (act === "move" || act === "trash") count++;
    }
    document.getElementById("selected-count").textContent = String(count);
    document.getElementById("btn-apply-selected").disabled = count === 0;
  }

  function renderTriage() {
    const report = state.report;
    if (!report) return;
    const s = report.summary;

    document.getElementById("scan-status").textContent =
      `Scanned ${report.folders_scanned.map((f) => f.name).join(" & ")} in ${report.duration_ms} ms · Last scan ${fmtTime(report.scanned_at)}`;

    document.getElementById("kpi-total").textContent = String(s.total_items);
    document.getElementById("kpi-total-size").textContent = fmtSize(s.total_bytes);
    document.getElementById("kpi-trash-size").textContent = fmtSize(s.reclaimable_bytes);
    document.getElementById("kpi-trash-count").textContent = `${s.counts.trash || 0} items → macOS Trash`;
    document.getElementById("kpi-move-count").textContent = String(s.counts.move || 0);
    document.getElementById("kpi-move-size").textContent = fmtSize(s.bytes_by_action.move || 0);
    document.getElementById("kpi-protected-count").textContent = String(s.protected_count || 0);

    // Category chips
    const strip = document.getElementById("category-strip");
    const cats = s.categories || [];
    strip.innerHTML =
      `<button class="cat-chip ${state.activeCategory === "all" ? "active" : ""}" data-cat="all">All <span>${s.total_items}</span></button>` +
      cats
        .map(
          (c) =>
            `<button class="cat-chip ${state.activeCategory === c.category ? "active" : ""}" data-cat="${esc(c.category)}">${esc(c.category)} <span>${c.count} · ${fmtSize(c.size_bytes)}</span></button>`
        )
        .join("");
    strip.querySelectorAll(".cat-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.activeCategory = chip.dataset.cat;
        renderTriage();
      });
    });

    // Table rows
    const rows = getFilteredItems();
    const tbody = document.getElementById("items-tbody");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No files match the current filters.</td></tr>`;
      updateApplyButton();
      return;
    }

    tbody.innerHTML = rows
      .map((it) => {
        const act = effectiveAction(it);
        const checked = state.selectedIds.has(it.id) ? "checked" : "";
        const icon = it.is_dir ? "📁" : "📄";
        const shield = it.protected ? `<span class="pill shield">🛡 Protected</span>` : "";
        const dup = it.duplicate_of ? `<span class="pill warn">SHA-256 Dup</span>` : "";
        const destDisplay =
          act === "trash"
            ? "macOS Trash (reversible)"
            : act === "move"
            ? (it.destination_path || "—").replace(/^\/Users\/[^/]+/, "~")
            : it.reason;

        return `<tr data-id="${esc(it.id)}">
          <td class="col-check"><input type="checkbox" class="row-check" data-id="${esc(it.id)}" ${checked} /></td>
          <td>
            <div class="file-name">${icon} ${esc(it.name)} ${shield} ${dup}</div>
            <div class="file-meta">${esc(it.folder_name)} · ${esc(it.rule_name)}</div>
          </td>
          <td>
            <select class="action-select act-${esc(act)}" data-id="${esc(it.id)}">
              <option value="move" ${act === "move" ? "selected" : ""} ${!it.destination_path ? "disabled" : ""}>Classify</option>
              <option value="trash" ${act === "trash" ? "selected" : ""}>Trash</option>
              <option value="review" ${act === "review" ? "selected" : ""}>Review</option>
              <option value="keep" ${act === "keep" ? "selected" : ""}>Keep</option>
            </select>
          </td>
          <td>
            <div><strong>${esc(it.category)}</strong></div>
            <div class="dest-path">${esc(destDisplay)}</div>
          </td>
          <td class="mono">${fmtSize(it.size_bytes)}</td>
          <td class="mono">${fmtAge(it.age_days)}</td>
          <td class="col-ops">
            <button class="icon-btn btn-explain" data-path="${esc(it.source_path)}" title="Explain rule decision">?</button>
            <button class="icon-btn btn-ql" data-path="${esc(it.source_path)}" title="Quick Look">👁</button>
            <button class="icon-btn btn-reveal" data-path="${esc(it.source_path)}" title="Reveal in Finder">↗</button>
          </td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll(".row-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedIds.add(cb.dataset.id);
        else state.selectedIds.delete(cb.dataset.id);
        updateApplyButton();
      });
    });

    tbody.querySelectorAll(".action-select").forEach((sel) => {
      sel.addEventListener("change", () => {
        const id = sel.dataset.id;
        state.overrides[id] = sel.value;
        sel.className = `action-select act-${sel.value}`;
        if (sel.value === "move" || sel.value === "trash") state.selectedIds.add(id);
        else state.selectedIds.delete(id);
        renderTriage();
      });
    });

    tbody.querySelectorAll(".btn-reveal").forEach((btn) => {
      btn.addEventListener("click", () => api("/api/macos/reveal", { method: "POST", body: { path: btn.dataset.path } }));
    });
    tbody.querySelectorAll(".btn-ql").forEach((btn) => {
      btn.addEventListener("click", () => api("/api/macos/quicklook", { method: "POST", body: { path: btn.dataset.path } }));
    });
    tbody.querySelectorAll(".btn-explain").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api("/api/explain", { method: "POST", body: { path: btn.dataset.path } });
        const d = res.decision;
        openModal(
          `Rule Explanation — ${d.name}`,
          `<div class="form-stack">
            <div><strong>Action:</strong> <span class="pill ${d.action === "trash" ? "danger" : "info"}">${esc(d.action.toUpperCase())}</span></div>
            <div><strong>Category:</strong> ${esc(d.category)}</div>
            <div><strong>Matched Rule:</strong> ${esc(d.rule_name)} (<span class="mono">${esc(d.rule_id)}</span>)</div>
            <div><strong>Reason:</strong> ${esc(d.reason)}</div>
            <div><strong>Protected:</strong> ${d.protected ? "Yes (shielded from auto-trash)" : "No"}</div>
            <div><strong>Signals:</strong> ${esc((d.signals || []).join(", ") || "none")}</div>
            <div><strong>macOS Metadata:</strong> <pre class="mono">${esc(JSON.stringify(res.macos_metadata, null, 2))}</pre></div>
          </div>`,
          [{ label: "Close", cls: "primary", onClick: closeModal }]
        );
      });
    });

    updateApplyButton();
  }

  // --- Tab 2: Duplicates & Big Wins ---
  function renderWins() {
    const report = state.report;
    if (!report) return;

    const dups = report.duplicate_groups || [];
    document.getElementById("dup-summary").textContent = `${dups.length} groups · ${fmtSize(report.summary.duplicate_wasted_bytes)}`;
    const dupList = document.getElementById("dup-list");
    dupList.innerHTML = dups.length
      ? dups
          .map(
            (g) => `<div class="sub-card">
              <div class="sub-card-head">
                <div class="sub-card-title">Keep: ${esc(g.keep_name)}</div>
                <span class="pill danger">Save ${fmtSize(g.wasted_bytes)}</span>
              </div>
              <div class="sub-card-body">
                <div>SHA-256: <span class="mono">${esc(g.sha256.slice(0, 16))}…</span></div>
                ${g.duplicate_paths.map((p) => `<div>🗑 Duplicate: <span class="mono">${esc(p.split("/").pop())}</span></div>`).join("")}
              </div>
            </div>`
          )
          .join("")
      : `<div class="muted-note">No exact duplicate files found.</div>`;

    const chains = report.version_chains || [];
    document.getElementById("version-summary").textContent =
      `${chains.length} families · ${fmtSize(report.summary.version_chain_reclaimable_bytes)}`;
    const verList = document.getElementById("version-list");
    verList.innerHTML = chains.length
      ? chains
          .map(
            (c, idx) => `<div class="sub-card">
              <div class="sub-card-head">
                <div class="sub-card-title">Latest: ${esc(c.latest_name)}</div>
                <button class="btn small secondary btn-trash-chain" data-idx="${idx}">
                  Trash ${c.older_items.length} Older (${fmtSize(c.reclaimable_bytes)})
                </button>
              </div>
              <div class="sub-card-body">
                ${c.older_items.map((o) => `<div>• ${esc(o.name)} (${fmtSize(o.size_bytes)}, ${fmtAge(o.age_days)} old)</div>`).join("")}
              </div>
            </div>`
          )
          .join("")
      : `<div class="muted-note">No superseded version chains detected.</div>`;

    verList.querySelectorAll(".btn-trash-chain").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const chain = chains[Number(btn.dataset.idx)];
        const paths = chain.older_items.map((o) => o.path);
        openModal(
          `Move ${paths.length} Older Versions to macOS Trash?`,
          `<p>Latest file <strong>${esc(chain.latest_name)}</strong> will remain untouched. The following older versions will move to macOS Trash (reversible via Undo):</p>
          <ul>${chain.older_items.map((o) => `<li>${esc(o.name)} (${fmtSize(o.size_bytes)})</li>`).join("")}</ul>`,
          [
            { label: "Cancel", cls: "ghost", onClick: closeModal },
            {
              label: `Move to Trash (${fmtSize(chain.reclaimable_bytes)})`,
              cls: "danger",
              onClick: async () => {
                closeModal();
                try {
                  const res = await api("/api/apply", {
                    method: "POST",
                    body: { trash_paths: paths, notes: `Superseded versions of ${chain.latest_name}` },
                  });
                  showToast(`Moved ${res.trashed} older versions to Trash (${fmtSize(res.reclaimed_bytes)} reclaimed)`);
                  await rescan();
                } catch (err) {
                  showToast(err.message, true);
                }
              },
            },
          ]
        );
      });
    });

    const bigWins = (report.items || [])
      .filter((it) => it.action === "trash")
      .sort((a, b) => b.size_bytes - a.size_bytes)
      .slice(0, 12);
    const bwEl = document.getElementById("big-wins-list");
    bwEl.innerHTML = bigWins.length
      ? bigWins
          .map(
            (it) => `<div class="sub-card">
              <div class="sub-card-head">
                <div class="sub-card-title">${it.is_dir ? "📁" : "📄"} ${esc(it.name)}</div>
                <span class="pill danger">${fmtSize(it.size_bytes)}</span>
              </div>
              <div class="sub-card-body">
                <div>${esc(it.category)} · ${esc(it.reason)}</div>
              </div>
            </div>`
          )
          .join("")
      : `<div class="muted-note">No trash candidates found!</div>`;
  }

  // --- Tab 3: Rules Studio ---
  function renderRules() {
    if (!state.config) return;
    const rules = [...state.config.rules].sort((a, b) => a.priority - b.priority);
    const list = document.getElementById("rules-list");
    list.innerHTML = rules
      .map(
        (r) => `<div class="rule-row ${r.enabled ? "" : "disabled"}">
          <div class="rule-prio">P${r.priority}</div>
          <div>
            <div class="rule-title">
              ${esc(r.name)}
              <span class="pill ${r.action === "trash" ? "danger" : r.action === "review" ? "warn" : "info"}">${esc(r.action)}</span>
              ${r.protected ? `<span class="pill shield">Protected</span>` : ""}
              ${r.auto_apply ? `<span class="pill success">Auto</span>` : `<span class="pill">Manual</span>`}
            </div>
            <div class="rule-desc">${esc(r.description)}</div>
            <div class="file-meta">
              Category: <strong>${esc(r.category)}</strong>
              ${r.destination ? ` · Dest: <span class="mono">${esc(r.destination)}</span>` : ""}
              ${r.min_age_days ? ` · Min age: ${r.min_age_days}d` : ""}
              ${r.trash_after_days ? ` · Trash after: ${r.trash_after_days}d` : ""}
            </div>
          </div>
          <div class="rule-controls">
            <label class="toggle-row" title="Enable/Disable">
              <input type="checkbox" class="rule-toggle" data-id="${esc(r.id)}" ${r.enabled ? "checked" : ""} />
            </label>
            <button class="btn small secondary rule-edit" data-id="${esc(r.id)}">Edit</button>
            ${!r.builtin ? `<button class="btn small ghost rule-del" data-id="${esc(r.id)}">✕</button>` : ""}
          </div>
        </div>`
      )
      .join("");

    list.querySelectorAll(".rule-toggle").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const rule = state.config.rules.find((x) => x.id === cb.dataset.id);
        if (!rule) return;
        rule.enabled = cb.checked;
        await saveConfigAndRefresh(`Rule "${rule.name}" ${rule.enabled ? "enabled" : "disabled"}`);
      });
    });

    list.querySelectorAll(".rule-edit").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rule = state.config.rules.find((x) => x.id === btn.dataset.id);
        if (rule) openRuleModal(rule);
      });
    });

    list.querySelectorAll(".rule-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.config.rules = state.config.rules.filter((x) => x.id !== btn.dataset.id);
        await saveConfigAndRefresh("Custom rule deleted");
      });
    });
  }

  function openRuleModal(existing = null) {
    const r = existing || {
      id: `custom_${Date.now()}`,
      name: "",
      description: "",
      enabled: true,
      priority: 62,
      action: "move",
      category: "Custom",
      destination: "Custom",
      folders: [],
      extensions: [],
      name_patterns: [],
      glob_patterns: [],
      exclude_patterns: [],
      match_mode: "all",
      target_kind: "file",
      min_age_days: 0,
      trash_after_days: null,
      protected: false,
      auto_apply: true,
      finder_tag: "",
      builtin: false,
    };

    openModal(
      existing ? `Edit Rule — ${r.name}` : "Create Custom Rule",
      `<div class="form-stack">
        <label class="field"><span>Rule Name</span><input id="rm-name" type="text" value="${esc(r.name)}" /></label>
        <label class="field"><span>Description</span><input id="rm-desc" type="text" value="${esc(r.description)}" /></label>
        <div class="split-grid">
          <label class="field"><span>Action</span>
            <select id="rm-action">
              <option value="move" ${r.action === "move" ? "selected" : ""}>Move / Classify</option>
              <option value="trash" ${r.action === "trash" ? "selected" : ""}>Move to Trash</option>
              <option value="review" ${r.action === "review" ? "selected" : ""}>Flag for Review</option>
              <option value="keep" ${r.action === "keep" ? "selected" : ""}>Keep in Place</option>
            </select>
          </label>
          <label class="field"><span>Priority (lower runs first)</span><input id="rm-prio" type="number" value="${r.priority}" /></label>
        </div>
        <div class="split-grid">
          <label class="field"><span>Category</span><input id="rm-cat" type="text" value="${esc(r.category)}" /></label>
          <label class="field"><span>Destination (supports {YYYY-MM})</span><input id="rm-dest" type="text" value="${esc(r.destination)}" /></label>
        </div>
        <label class="field"><span>Extensions (comma-separated, e.g. .pdf, .docx)</span><input id="rm-exts" type="text" value="${esc((r.extensions || []).join(", "))}" /></label>
        <label class="field"><span>Filename Regex Patterns (one per line)</span><textarea id="rm-pats" rows="3">${esc((r.name_patterns || []).join("\n"))}</textarea></label>
        <div class="split-grid">
          <label class="field"><span>Match Mode</span>
            <select id="rm-mode">
              <option value="all" ${r.match_mode === "all" ? "selected" : ""}>Match ALL criteria (AND)</option>
              <option value="any" ${r.match_mode === "any" ? "selected" : ""}>Match ANY criterion (OR)</option>
            </select>
          </label>
          <label class="field"><span>Min Age (days)</span><input id="rm-age" type="number" step="0.5" value="${r.min_age_days || 0}" /></label>
        </div>
        <label class="field"><span>Auto-Trash After (days, optional — leave blank to never auto-trash)</span>
          <input id="rm-trash-after" type="number" step="1" value="${r.trash_after_days ?? ""}" />
        </label>
        <label class="toggle-row"><input id="rm-auto" type="checkbox" ${r.auto_apply ? "checked" : ""} /><span>Eligible for Safe Auto-Tidy</span></label>
        <label class="toggle-row"><input id="rm-prot" type="checkbox" ${r.protected ? "checked" : ""} /><span>Protected (never auto-trashed)</span></label>
      </div>`,
      [
        { label: "Cancel", cls: "ghost", onClick: closeModal },
        {
          label: "Save Rule",
          cls: "primary",
          onClick: async () => {
            const name = document.getElementById("rm-name").value.trim();
            if (!name) return showToast("Rule name is required", true);
            const updated = {
              ...r,
              name,
              description: document.getElementById("rm-desc").value.trim(),
              action: document.getElementById("rm-action").value,
              priority: Number(document.getElementById("rm-prio").value) || 50,
              category: document.getElementById("rm-cat").value.trim() || "Custom",
              destination: document.getElementById("rm-dest").value.trim(),
              extensions: document
                .getElementById("rm-exts")
                .value.split(",")
                .map((x) => x.trim().toLowerCase())
                .filter(Boolean)
                .map((x) => (x.startsWith(".") ? x : `.${x}`)),
              name_patterns: document
                .getElementById("rm-pats")
                .value.split("\n")
                .map((x) => x.trim())
                .filter(Boolean),
              match_mode: document.getElementById("rm-mode").value,
              min_age_days: Number(document.getElementById("rm-age").value) || 0,
              trash_after_days: document.getElementById("rm-trash-after").value.trim()
                ? Number(document.getElementById("rm-trash-after").value)
                : null,
              auto_apply: document.getElementById("rm-auto").checked,
              protected: document.getElementById("rm-prot").checked,
            };
            if (existing) {
              const idx = state.config.rules.findIndex((x) => x.id === existing.id);
              if (idx >= 0) state.config.rules[idx] = updated;
            } else {
              state.config.rules.push(updated);
            }
            closeModal();
            await saveConfigAndRefresh(`Saved rule "${name}"`);
          },
        },
      ]
    );
  }

  // --- Tab 4: Folders & Automation ---
  function renderAutomation() {
    if (!state.config) return;
    const list = document.getElementById("folders-list");
    list.innerHTML = state.config.folders
      .map(
        (f) => `<div class="sub-card">
          <div class="sub-card-head">
            <div class="sub-card-title">📁 ${esc(f.name)}</div>
            <div class="rule-controls">
              <label class="toggle-row">
                <input type="checkbox" class="folder-toggle" data-id="${esc(f.id)}" ${f.enabled ? "checked" : ""} />
                <span>Active</span>
              </label>
              <button class="btn small ghost folder-del" data-id="${esc(f.id)}">Remove</button>
            </div>
          </div>
          <div class="sub-card-body">
            <div>Source: <span class="mono">${esc(f.path)}</span></div>
            <div>Sorted Destination: <span class="mono">${esc(f.destination_root || `${f.path}/_Sorted`)}</span></div>
          </div>
        </div>`
      )
      .join("");

    list.querySelectorAll(".folder-toggle").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const f = state.config.folders.find((x) => x.id === cb.dataset.id);
        if (!f) return;
        f.enabled = cb.checked;
        await saveConfigAndRefresh(`Folder "${f.name}" ${f.enabled ? "enabled" : "paused"}`);
      });
    });

    list.querySelectorAll(".folder-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.config.folders = state.config.folders.filter((x) => x.id !== btn.dataset.id);
        await saveConfigAndRefresh("Folder removed from watch list");
      });
    });

    const auto = state.config.automation;
    document.getElementById("auto-mode").value = auto.mode || "manual";
    document.getElementById("auto-interval").value = auto.schedule_interval_minutes || 60;
    document.getElementById("auto-cooldown").value = auto.cooldown_seconds || 120;
    document.getElementById("auto-watch").checked = !!auto.watch_enabled;
    document.getElementById("auto-notify").checked = !!auto.notify_on_run;
    document.getElementById("auto-tags").checked = !!auto.apply_finder_tags;

    const la = state.health?.launch_agent;
    const pill = document.getElementById("daemon-pill");
    pill.textContent = la?.loaded ? "Running" : "Stopped";
    pill.className = la?.loaded ? "pill success" : "pill";
    document.getElementById("daemon-detail").textContent = la?.installed
      ? `Plist: ${la.plist_path} · Interval: ${Math.round((la.interval_seconds || 0) / 60)} min`
      : "No background LaunchAgent installed yet (runs manually only).";

    const scLoc = state.health?.screenshot_location || "~/Desktop";
    document.getElementById("screenshot-path").value = scLoc.endsWith("/Desktop") ? "~/Pictures/Screenshots" : scLoc;
    document.getElementById("screenshot-current").textContent = `Current macOS screenshot folder: ${scLoc}`;
  }

  // --- Tab 5: History & Undo ---
  function renderHistory() {
    const el = document.getElementById("history-list");
    if (!state.history.length) {
      el.innerHTML = `<div class="muted-note">No actions have been applied yet. Every future move or Trash run will appear here with 1-click Undo.</div>`;
      return;
    }

    el.innerHTML = state.history
      .map(
        (r) => `<div class="sub-card">
          <div class="sub-card-head">
            <div>
              <div class="sub-card-title">${esc(r.run_id)} <span class="pill">${esc(r.mode)}</span></div>
              <div class="file-meta">${fmtTime(r.started_at)} · ${r.moved_count} moved · ${r.trashed_count} trashed (${fmtSize(r.reclaimed_bytes)})</div>
            </div>
            <div class="rule-controls">
              <button class="btn small ghost btn-inspect-run" data-run="${esc(r.run_id)}">Details</button>
              ${
                r.undoable_count > 0
                  ? `<button class="btn small secondary btn-undo-run" data-run="${esc(r.run_id)}">↩ Undo All (${r.undoable_count})</button>`
                  : `<span class="pill success">Undone</span>`
              }
            </div>
          </div>
          <div id="run-ops-${esc(r.run_id)}" class="sub-card-body hidden"></div>
        </div>`
      )
      .join("");

    el.querySelectorAll(".btn-undo-run").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api("/api/undo", { method: "POST", body: { run_id: btn.dataset.run } });
          showToast(`Restored ${res.restored} items from ${btn.dataset.run}`);
          await rescan();
        } catch (err) {
          showToast(`Undo error: ${err.message}`, true);
        }
      });
    });

    el.querySelectorAll(".btn-inspect-run").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const runId = btn.dataset.run;
        const container = document.getElementById(`run-ops-${runId}`);
        if (!container.classList.contains("hidden")) {
          container.classList.add("hidden");
          return;
        }
        const detail = await api(`/api/history/${encodeURIComponent(runId)}`);
        container.innerHTML = (detail.operations || [])
          .map(
            (op) => `<div style="display:flex;justify-content:space-between;gap:8px;padding:4px 0;border-top:1px solid var(--border);">
              <div>
                <span class="pill ${op.action === "trash" ? "danger" : "info"}">${esc(op.action)}</span>
                <span class="mono">${esc(op.src_path.split("/").pop())}</span>
                → <span class="mono">${esc((op.dst_path || "").replace(/^\/Users\/[^/]+/, "~"))}</span>
              </div>
              ${
                op.status === "applied"
                  ? `<button class="btn small ghost btn-undo-op" data-op="${esc(op.op_id)}">↩ Undo</button>`
                  : `<span class="pill">${esc(op.status)}</span>`
              }
            </div>`
          )
          .join("");
        container.classList.remove("hidden");
        container.querySelectorAll(".btn-undo-op").forEach((ub) => {
          ub.addEventListener("click", async () => {
            try {
              await api("/api/undo", { method: "POST", body: { op_id: ub.dataset.op } });
              showToast("Restored file to original location");
              await rescan();
            } catch (err) {
              showToast(err.message, true);
            }
          });
        });
      });
    });
  }

  async function saveConfigAndRefresh(msg) {
    try {
      await api("/api/config", { method: "PUT", body: state.config });
      showToast(msg);
      await rescan();
    } catch (err) {
      showToast(err.message, true);
      state.config = await api("/api/config");
      renderAll();
    }
  }

  // --- Event Listeners ---
  document.getElementById("btn-rescan").addEventListener("click", rescan);
  document.getElementById("search-input").addEventListener("input", renderTriage);
  document.getElementById("filter-folder").addEventListener("change", renderTriage);
  document.getElementById("filter-action").addEventListener("change", renderTriage);
  document.getElementById("sort-by").addEventListener("change", renderTriage);

  document.getElementById("check-all").addEventListener("change", (e) => {
    const visible = getFilteredItems();
    visible.forEach((it) => {
      if (e.target.checked) state.selectedIds.add(it.id);
      else state.selectedIds.delete(it.id);
    });
    renderTriage();
  });

  document.getElementById("btn-select-safe").addEventListener("click", () => {
    autoSelectSafeItems();
    renderTriage();
  });

  document.getElementById("btn-select-trash").addEventListener("click", () => {
    state.selectedIds.clear();
    (state.report?.items || []).forEach((it) => {
      if (effectiveAction(it) === "trash" && !it.protected) state.selectedIds.add(it.id);
    });
    renderTriage();
  });

  document.getElementById("btn-select-none").addEventListener("click", () => {
    state.selectedIds.clear();
    renderTriage();
  });

  document.getElementById("btn-dry-run").addEventListener("click", async () => {
    try {
      const res = await api("/api/apply", {
        method: "POST",
        body: {
          dry_run: true,
          selected_ids: [...state.selectedIds],
          overrides: state.overrides,
        },
      });
      openModal(
        "Dry-Run Simulation (No Files Modified)",
        `<p>If applied now, Declutter would:</p>
        <ul>
          <li><strong>Classify / Move:</strong> ${res.moved} items</li>
          <li><strong>Move to macOS Trash:</strong> ${res.trashed} items (${fmtSize(res.reclaimed_bytes)} reclaimed)</li>
          <li><strong>Skipped / Kept:</strong> ${res.skipped} items</li>
        </ul>
        <p class="muted-note">All moves and Trash operations are recorded in SQLite with 1-click Undo.</p>`,
        [{ label: "Got It", cls: "primary", onClick: closeModal }]
      );
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-apply-selected").addEventListener("click", () => {
    const items = state.report?.items || [];
    let moves = 0, trashes = 0, trashBytes = 0;
    for (const it of items) {
      if (!state.selectedIds.has(it.id)) continue;
      const act = effectiveAction(it);
      if (act === "move") moves++;
      if (act === "trash") {
        trashes++;
        trashBytes += it.size_bytes;
      }
    }
    openModal(
      "Confirm Declutter Run",
      `<p>Ready to execute on <strong>${moves + trashes}</strong> selected items:</p>
      <ul>
        <li><strong>Classify / Move:</strong> ${moves} items into sorted subfolders</li>
        <li><strong>Move to macOS Trash:</strong> ${trashes} items (${fmtSize(trashBytes)} reclaimed — reversible via Put Back &amp; Undo)</li>
      </ul>`,
      [
        { label: "Cancel", cls: "ghost", onClick: closeModal },
        {
          label: "Apply Now",
          cls: "primary",
          onClick: async () => {
            closeModal();
            try {
              const res = await api("/api/apply", {
                method: "POST",
                body: {
                  dry_run: false,
                  selected_ids: [...state.selectedIds],
                  overrides: state.overrides,
                },
              });
              showToast(`Done! ${res.moved} sorted · ${res.trashed} trashed (${fmtSize(res.reclaimed_bytes)}). Run ${res.run_id}`);
              await rescan();
            } catch (err) {
              showToast(`Apply failed: ${err.message}`, true);
            }
          },
        },
      ]
    );
  });

  document.getElementById("btn-undo-quick").addEventListener("click", async () => {
    try {
      const res = await api("/api/undo", { method: "POST", body: {} });
      showToast(`Undid ${res.run_id}: restored ${res.restored} items`);
      await rescan();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-test-rule").addEventListener("click", async () => {
    const p = document.getElementById("tester-input").value.trim();
    if (!p) return;
    try {
      const res = await api("/api/explain", { method: "POST", body: { path: p } });
      const d = res.decision;
      const out = document.getElementById("tester-output");
      out.innerHTML = `<div><strong>Decision:</strong> <span class="pill ${d.action === "trash" ? "danger" : "info"}">${esc(d.action.toUpperCase())}</span> → <strong>${esc(d.category)}</strong> (${esc(d.rule_name)})</div>
        <div class="muted-note">${esc(d.reason)}</div>`;
      out.classList.remove("hidden");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-add-rule").addEventListener("click", () => openRuleModal(null));
  document.getElementById("btn-reset-rules").addEventListener("click", async () => {
    const res = await api("/api/config/reset-rules", { method: "POST", body: {} });
    state.config = res.config;
    showToast("Built-in rules restored to defaults (custom rules kept)");
    await rescan();
  });

  document.getElementById("btn-add-folder").addEventListener("click", () => {
    openModal(
      "Add Watched Folder",
      `<div class="form-stack">
        <label class="field"><span>Display Name</span><input id="af-name" type="text" placeholder="e.g. Documents Inbox" /></label>
        <label class="field"><span>Folder Path</span><input id="af-path" type="text" placeholder="~/Documents/Inbox" /></label>
        <label class="field"><span>Sorted Destination Root (optional)</span><input id="af-dest" type="text" placeholder="Leave blank for <folder>/_Sorted" /></label>
      </div>`,
      [
        { label: "Cancel", cls: "ghost", onClick: closeModal },
        {
          label: "Add Folder",
          cls: "primary",
          onClick: async () => {
            const name = document.getElementById("af-name").value.trim();
            const path = document.getElementById("af-path").value.trim();
            const dest = document.getElementById("af-dest").value.trim();
            if (!name || !path) return showToast("Name and folder path are required", true);
            const id = name.toLowerCase().replace(/[^a-z0-9]+/g, "_") + "_" + Date.now().toString(36);
            state.config.folders.push({
              id,
              name,
              path,
              enabled: true,
              destination_root: dest,
              include_subfolders: false,
              skip_dirs: ["_Sorted"],
            });
            closeModal();
            await saveConfigAndRefresh(`Added watched folder "${name}"`);
          },
        },
      ]
    );
  });

  document.getElementById("btn-save-automation").addEventListener("click", async () => {
    const mode = document.getElementById("auto-mode").value;
    const interval = Number(document.getElementById("auto-interval").value) || 60;
    const cooldown = Number(document.getElementById("auto-cooldown").value) || 120;
    const watch = document.getElementById("auto-watch").checked;
    const notify = document.getElementById("auto-notify").checked;
    const tags = document.getElementById("auto-tags").checked;

    state.config.automation = {
      ...state.config.automation,
      mode,
      schedule_interval_minutes: interval,
      cooldown_seconds: cooldown,
      watch_enabled: watch,
      notify_on_run: notify,
      apply_finder_tags: tags,
    };

    try {
      await api("/api/config", { method: "PUT", body: state.config });
      if (mode === "manual") {
        const res = await api("/api/daemon/uninstall", { method: "POST", body: {} });
        state.health.launch_agent = res.launch_agent;
        showToast("Settings saved (background agent disabled)");
      } else {
        const res = await api("/api/daemon/install", {
          method: "POST",
          body: { mode, interval_minutes: interval, watch_enabled: watch },
        });
        state.health.launch_agent = res.launch_agent;
        showToast(`Background automation active (${mode}, every ${interval}m)`);
      }
      renderAutomation();
      renderBadges();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-stop-daemon").addEventListener("click", async () => {
    try {
      const res = await api("/api/daemon/uninstall", { method: "POST", body: {} });
      state.health.launch_agent = res.launch_agent;
      state.config.automation.mode = "manual";
      renderAutomation();
      renderBadges();
      showToast("Background LaunchAgent disabled");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-set-screenshots").addEventListener("click", async () => {
    const loc = document.getElementById("screenshot-path").value.trim();
    if (!loc) return;
    try {
      const res = await api("/api/macos/screenshots", { method: "POST", body: { location: loc } });
      state.health.screenshot_location = res.location;
      renderAutomation();
      showToast(`macOS screenshots will now save directly to ${res.location}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-refresh-history").addEventListener("click", loadHistory);
  document.getElementById("btn-open-license").addEventListener("click", openLicenseModal);

  document.getElementById("btn-sr-save-key").addEventListener("click", async () => {
    const val = document.getElementById("sr-api-key").value.trim();
    if (!val) return showToast("Enter your Anthropic API key", true);
    try {
      const res = await api("/api/smart-rename/key", { method: "POST", body: { api_key: val } });
      document.getElementById("sr-api-key").value = "";
      if (state.license) state.license.smart_rename_key = res.key_status;
      renderLicenseSummary();
      showToast("Anthropic API key saved securely to macOS Keychain");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-sr-clear-key").addEventListener("click", async () => {
    try {
      const res = await api("/api/smart-rename/key", { method: "POST", body: { clear: true } });
      if (state.license) state.license.smart_rename_key = res.key_status;
      renderLicenseSummary();
      showToast("Anthropic API key cleared from Keychain");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-sr-preview").addEventListener("click", async () => {
    const provider = document.getElementById("sr-provider").value;
    const autoFile = document.getElementById("sr-auto-file").checked;
    try {
      showToast("Inspecting messy PDFs & screenshots (read-only preview)...");
      const res = await api("/api/smart-rename/preview", {
        method: "POST",
        body: { provider, auto_file: autoFile, allow_local_fallback: provider !== "anthropic" },
      });
      state.renameProposals = res.proposals || [];
      state.renameBlocked = res.blocked || [];
      state.renameSelectedIds = new Set(state.renameProposals.map((p) => p.proposal_id));
      state.renameOverrides = {};
      if (res.entitlements) state.license = res.entitlements;
      renderLicenseSummary();
      renderSmartRename();
      if ((res.errors || []).length) {
        showToast(`${state.renameProposals.length} previewed · ${res.errors.length} skipped (${res.errors[0].error})`, true);
      } else {
        showToast(`Preview ready: ${state.renameProposals.length} files analyzed (0 files changed)`);
      }
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("sr-check-all").addEventListener("change", (e) => {
    state.renameProposals.forEach((p) => {
      if (e.target.checked) state.renameSelectedIds.add(p.proposal_id);
      else state.renameSelectedIds.delete(p.proposal_id);
    });
    renderSmartRename();
  });

  document.getElementById("btn-sr-dry-run").addEventListener("click", async () => {
    try {
      const res = await api("/api/smart-rename/apply", {
        method: "POST",
        body: {
          dry_run: true,
          selected_ids: [...state.renameSelectedIds],
          rename_overrides: state.renameOverrides,
        },
      });
      const rows = (res.operations || [])
        .map((o) => `<li><span class="mono">${esc(o.src_path.split("/").pop())}</span> → <span class="mono">${esc((o.dst_path || "").replace(/^\/Users\/[^/]+/, "~"))}</span></li>`)
        .join("");
      openModal(
        "Smart Rename Dry-Run Diff (0 Files Modified)",
        `<p>Simulated ${res.renamed} renames:</p><ul>${rows}</ul><p class="muted-note">Collision-safe naming and SQLite 1-click Undo apply automatically on execution.</p>`,
        [{ label: "Close", cls: "primary", onClick: closeModal }]
      );
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-sr-apply").addEventListener("click", async () => {
    try {
      const res = await api("/api/smart-rename/apply", {
        method: "POST",
        body: {
          dry_run: false,
          selected_ids: [...state.renameSelectedIds],
          rename_overrides: state.renameOverrides,
        },
      });
      if (res.entitlements) state.license = res.entitlements;
      renderLicenseSummary();
      state.renameProposals = [];
      state.renameSelectedIds.clear();
      renderSmartRename();
      showToast(`Renamed & filed ${res.renamed} files (1-click Undo: ${res.run_id})`);
      await rescan();
    } catch (err) {
      showToast(err.message, true);
      if (String(err.message).toLowerCase().includes("license")) {
        openLicenseModal();
      }
    }
  });

  // Boot!
  loadAll();
})();
