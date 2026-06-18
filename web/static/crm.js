"use strict";

const state = {
  requests: [],
  filtered: [],
  activeRecordId: null,
  detail: null,
  pollTimer: null,
  activeJobId: null,
  auth: { loggedIn: false, checking: false },
  loginPollTimer: null,
};

// ----------------------------------------------------------- utilities

const $ = (sel) => document.querySelector(sel);

function showToast(message, kind = "info", duration = 3500) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `toast toast--${kind}`;
  setTimeout(() => {
    toast.classList.add("toast--hidden");
  }, duration);
}

function escapeHtml(s) {
  if (s == null) return "";
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatSize(bytes) {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function stateClass(stateLabel) {
  if (!stateLabel) return "";
  const lower = stateLabel.toLowerCase().replace(/\s+/g, "");
  return `state--${lower}`;
}

async function api(url, opts = {}) {
  const response = await fetch(url, opts);
  const text = await response.text();
  let data;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text };
  }
  if (!response.ok) {
    const message = (data && data.error) || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return data;
}

// ----------------------------------------------------------- rendering

function renderRequestList() {
  const container = $("#requests-list");
  const filter = $("#filter-input").value.trim().toLowerCase();
  state.filtered = state.requests.filter((r) => {
    if (!filter) return true;
    return (
      (r.name || "").toLowerCase().includes(filter) ||
      (r.reg_number || "").toLowerCase().includes(filter) ||
      (r.organization_name || "").toLowerCase().includes(filter)
    );
  });

  if (state.filtered.length === 0) {
    container.innerHTML = `<p class="placeholder">Ничего не найдено.</p>`;
    return;
  }

  container.innerHTML = state.filtered
    .map((r) => {
      const activeCls =
        state.activeRecordId === r.record_id ? " request-row--active" : "";
      const sc = stateClass(r.state);
      return `
        <div class="request-row${activeCls}" data-record-id="${escapeHtml(r.record_id)}">
          <div class="request-row__reg">${escapeHtml(r.reg_number || "—")}</div>
          <div>
            <p class="request-row__title">${escapeHtml(r.organization_name || r.name)}</p>
            <div class="request-row__meta">
              <span>📅 ${formatDate(r.created_date)}</span>
              <span>👤 ${escapeHtml(r.owner || "—")}</span>
              <span>⏰ ${formatDate(r.deadline)}</span>
            </div>
          </div>
          <span class="state-pill ${sc}">${escapeHtml(r.state || "—")}</span>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".request-row").forEach((row) => {
    row.addEventListener("click", () => {
      const id = row.getAttribute("data-record-id");
      state.activeRecordId = id;
      container.querySelectorAll(".request-row").forEach((r) =>
        r.classList.remove("request-row--active")
      );
      row.classList.add("request-row--active");
      fetchDetail(id);
    });
  });
}

function renderDetail() {
  const pane = $("#detail-pane");
  if (!state.detail) {
    pane.innerHTML = `<p class="placeholder">Выберите запрос слева.</p>`;
    return;
  }
  const d = state.detail;
  const sc = stateClass(d.state);
  const filesHtml = (d.files || [])
    .map(
      (f) => `
      <div class="detail__file">
        <span class="detail__file-icon">${escapeHtml(f.type || "?")}</span>
        <span class="detail__file-name">${escapeHtml(f.name)}</span>
        <span class="detail__file-size">${formatSize(f.size)}</span>
      </div>
    `
    )
    .join("");

  const hasExcel = (d.files || []).some(
    (f) => (f.type || "").toLowerCase() === "xlsx" || /\.xlsx$/i.test(f.name)
  );

  pane.innerHTML = `
    <p class="detail__reg">${escapeHtml(d.reg_number || "—")}</p>
    <h2 class="detail__title">${escapeHtml(d.organization_name || d.name)}</h2>
    <span class="state-pill ${sc}">${escapeHtml(d.state || "—")}</span>

    <div class="detail__section">
      <h3>Параметры</h3>
      <dl class="detail__dl">
        <dt>ИНН</dt><dd>${escapeHtml(d.inn || "—")}</dd>
        <dt>Продукт</dt><dd>${escapeHtml(d.sub_product || "—")}</dd>
        <dt>Ответственный</dt><dd>${escapeHtml(d.owner || "—")}</dd>
        <dt>Банк</dt><dd>${escapeHtml(d.territorial_bank || "—")}</dd>
        <dt>Сегмент</dt><dd>${escapeHtml(d.customer_segment || "—")}</dd>
        <dt>Срок</dt><dd>${formatDate(d.deadline)}</dd>
        <dt>Создан</dt><dd>${formatDate(d.created_date)}</dd>
      </dl>
    </div>

    ${
      d.comment
        ? `<div class="detail__section">
            <h3>Комментарий</h3>
            <div class="detail__comment">${escapeHtml(d.comment)}</div>
          </div>`
        : ""
    }

    <div class="detail__section">
      <h3>Файлы (${(d.files || []).length})</h3>
      <div class="detail__files">
        ${filesHtml || `<p class="placeholder">Вложений нет</p>`}
      </div>
    </div>

    <div class="detail__actions">
      <button id="process-btn" class="btn" type="button" ${
        !hasExcel ? "disabled" : ""
      }>
        ${hasExcel ? "Обработать ТЗ" : "Нет Excel для обработки"}
      </button>
      <a class="btn btn--ghost btn--sm" href="${escapeHtml(d.web_url)}" target="_blank" rel="noopener">
        Открыть в CRM ↗
      </a>
    </div>

    <div id="progress-pane" class="progress" hidden></div>
  `;

  const processBtn = $("#process-btn");
  if (processBtn && hasExcel) {
    processBtn.addEventListener("click", startProcessing);
  }
}

function renderProgress(job) {
  const pane = $("#progress-pane");
  if (!pane) return;
  pane.hidden = false;

  const stepsHtml = (job.steps || [])
    .map((s) => {
      const cls = `progress__step--${s.status}`;
      return `<li class="progress__step ${cls}">
        <span class="progress__dot"></span>
        <span>${escapeHtml(s.title)}${
          s.detail && s.status !== "pending" ? ` — ${escapeHtml(s.detail)}` : ""
        }</span>
      </li>`;
    })
    .join("");

  pane.innerHTML = `
    <div class="progress__head">
      <span>${escapeHtml(job.message || "")}</span>
      <span>${job.progress || 0}%</span>
    </div>
    <div class="progress__bar">
      <div class="progress__bar-fill" style="width:${job.progress || 0}%"></div>
    </div>
    <ul class="progress__steps">${stepsHtml}</ul>
  `;

  if (job.status === "completed" && job.download_url) {
    pane.innerHTML += `
      <div class="detail__actions" style="margin-top:16px;padding-top:0;border-top:none">
        <a class="btn" href="${job.download_url}" download>⬇ Скачать notebook</a>
      </div>
    `;
    showToast("Ноутбук готов!", "success");
    stopPolling();
  } else if (job.status === "failed") {
    showToast(`Ошибка: ${job.error || "неизвестная"}`, "error", 6000);
    stopPolling();
  } else if (job.status === "needs_revision") {
    showToast("Бриф требует доработки — см. замечания.", "error", 6000);
    stopPolling();
  } else if (job.status === "cancelled") {
    stopPolling();
  }
}

// ----------------------------------------------------------- API calls

async function fetchRequests() {
  const container = $("#requests-list");
  container.innerHTML = `<p class="placeholder">Загрузка…</p>`;
  try {
    const data = await api("/api/crm/requests");
    state.requests = data.requests || [];
    renderRequestList();
  } catch (exc) {
    container.innerHTML = `<p class="placeholder" style="color:var(--danger)">
      Не удалось загрузить: ${escapeHtml(exc.message)}
    </p>
    <p class="placeholder" style="font-size:11px">
      Проверьте, что выполнен вход в CRM (python scripts/sbercrm_login.py).
    </p>`;
  }
}

async function fetchDetail(recordId) {
  const pane = $("#detail-pane");
  pane.innerHTML = `<p class="placeholder">Загрузка…</p>`;
  try {
    state.detail = await api(`/api/crm/requests/${encodeURIComponent(recordId)}`);
    renderDetail();
  } catch (exc) {
    pane.innerHTML = `<p class="placeholder" style="color:var(--danger)">
      Ошибка: ${escapeHtml(exc.message)}
    </p>`;
  }
}

async function startProcessing() {
  if (!state.activeRecordId) return;
  const btn = $("#process-btn");
  btn.disabled = true;
  btn.textContent = "Запускаю…";
  try {
    const job = await api(
      `/api/crm/process/${encodeURIComponent(state.activeRecordId)}`,
      { method: "POST" }
    );
    state.activeJobId = job.job_id;
    renderProgress(job);
    startPolling();
    showToast("Задача запущена. Идёт генерация…", "info");
  } catch (exc) {
    btn.disabled = false;
    btn.textContent = "Обработать ТЗ";
    showToast(`Не удалось запустить: ${exc.message}`, "error");
  }
}

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(pollJob, 1500);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function pollJob() {
  if (!state.activeJobId) return;
  try {
    const job = await api(`/api/jobs/${state.activeJobId}`);
    renderProgress(job);
  } catch (exc) {
    console.error("Polling failed", exc);
  }
}

// ----------------------------------------------------------- auth gating

function setAuthBadge(kind, label) {
  const badge = $("#auth-badge");
  badge.className = `sidebar__item sidebar__item--static auth-badge auth-badge--${kind}`;
  badge.querySelector(".auth-badge__label").textContent = label;
  badge.hidden = false;
  badge.onclick = () => {
    // Click on the badge always re-checks, and opens modal if logged out.
    checkAuth(true);
  };
}

function setLayoutLocked(locked) {
  const layout = $(".main");
  if (locked) {
    layout.classList.add("main--locked");
    $("#filter-input").disabled = true;
    $("#refresh-btn").disabled = true;
  } else {
    layout.classList.remove("main--locked");
    $("#filter-input").disabled = false;
    $("#refresh-btn").disabled = false;
  }
}

function showLoginModal(reason = null) {
  const modal = $("#login-modal");
  modal.hidden = false;
  resetLoginModal();
  if (reason) {
    const err = $("#login-modal-error");
    err.textContent = reason;
    err.hidden = false;
  }
}

function hideLoginModal() {
  $("#login-modal").hidden = true;
  resetLoginModal();
}

function resetLoginModal() {
  const body = $("#login-modal-body");
  body.innerHTML = `
    <button id="login-start-btn" class="btn btn--lg" type="button">
      Войти через Sber CRM
    </button>
  `;
  $("#login-start-btn").addEventListener("click", startLogin);
  $("#login-modal-error").hidden = true;
}

function showLoginSpinner(elapsed = 0) {
  const body = $("#login-modal-body");
  body.innerHTML = `
    <div class="modal__spinner-block">
      <div class="modal__icon modal__icon--spinner">⏳</div>
      <div class="modal__spinner-text">
        Ожидание входа… Завершите авторизацию в открывшемся окне браузера.
      </div>
      <div class="modal__spinner-elapsed">Прошло: ${elapsed}с</div>
      <button id="login-cancel-btn" class="btn btn--ghost btn--sm" type="button">
        Отмена
      </button>
    </div>
  `;
  $("#login-cancel-btn").addEventListener("click", cancelLogin);
}

function showLoginResult(success, errorMessage) {
  const body = $("#login-modal-body");
  const err = $("#login-modal-error");
  if (success) {
    body.innerHTML = `
      <div class="modal__spinner-block">
        <div class="modal__icon modal__icon--done">✓</div>
        <div class="modal__spinner-text">Успешно! Перенагружаю список запросов…</div>
      </div>
    `;
    setTimeout(() => {
      hideLoginModal();
      checkAuthAndLoad();
    }, 1200);
  } else {
    body.innerHTML = `
      <button id="login-start-btn" class="btn btn--lg" type="button">
        Попробовать снова
      </button>
    `;
    $("#login-start-btn").addEventListener("click", startLogin);
    err.textContent = errorMessage || "Вход не удался. Проверьте, что завершили авторизацию в открывшемся окне.";
    err.hidden = false;
  }
}

async function checkAuth(showModalIfOut = false) {
  setAuthBadge("checking", "Проверяю…");
  state.auth.checking = true;
  try {
    const data = await api("/api/crm/auth/status");
    state.auth.loggedIn = !!data.logged_in;
    state.auth.checking = false;
    if (data.logged_in) {
      setAuthBadge("in", "CRM подключена");
      return true;
    }
    setAuthBadge("out", "CRM: нет входа");
    if (showModalIfOut) showLoginModal(data.error);
    return false;
  } catch (exc) {
    state.auth.checking = false;
    setAuthBadge("out", "CRM: ошибка");
    if (showModalIfOut) showLoginModal(exc.message);
    return false;
  }
}

async function checkAuthAndLoad() {
  const ok = await checkAuth(true);
  if (ok) {
    setLayoutLocked(false);
    await fetchRequests();
  } else {
    setLayoutLocked(true);
    $("#requests-list").innerHTML = `<p class="placeholder">Требуется вход в Sber CRM.</p>`;
  }
}

async function startLogin() {
  const btn = $("#login-start-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Запускаю…";
  }
  $("#login-modal-error").hidden = true;
  try {
    const data = await api("/api/crm/auth/login", { method: "POST" });
    if (!data.started && !data.already_running) {
      showLoginResult(false, data.error || "Не удалось запустить браузер.");
      return;
    }
    showLoginSpinner(0);
    startLoginPolling();
  } catch (exc) {
    showLoginResult(false, exc.message);
  }
}

function cancelLogin() {
  stopLoginPolling();
  resetLoginModal();
}

function startLoginPolling() {
  stopLoginPolling();
  let ticks = 0;
  state.loginPollTimer = setInterval(async () => {
    ticks += 1;
    try {
      const data = await api("/api/crm/auth/wait");
      if (data.running) {
        showLoginSpinner(data.elapsed);
        return;
      }
      if (data.completed) {
        stopLoginPolling();
        if (data.logged_in) {
          showLoginResult(true);
        } else {
          showLoginResult(false, data.error);
        }
      }
    } catch (exc) {
      console.error("login poll failed", exc);
    }
  }, 1500);
}

function stopLoginPolling() {
  if (state.loginPollTimer) {
    clearInterval(state.loginPollTimer);
    state.loginPollTimer = null;
  }
}

// ----------------------------------------------------------- bootstrap

document.addEventListener("DOMContentLoaded", () => {
  $("#refresh-btn").addEventListener("click", () => {
    if (!state.auth.loggedIn) {
      showLoginModal();
      return;
    }
    fetchRequests();
  });
  // Sidebar refresh button (same action)
  const sidebarRefresh = $("#refresh-sidebar-btn");
  if (sidebarRefresh) {
    sidebarRefresh.addEventListener("click", () => {
      if (!state.auth.loggedIn) {
        showLoginModal();
        return;
      }
      fetchRequests();
    });
  }
  $("#filter-input").addEventListener("input", renderRequestList);

  // Close modal on backdrop click / Esc.
  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => {
      if (!state.loginPollTimer) hideLoginModal();
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#login-modal").hidden) {
      // Don't hide during spinner — user must explicitly cancel.
      if (!state.loginPollTimer) hideLoginModal();
    }
  });

  checkAuthAndLoad();
});
