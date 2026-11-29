/* سكربتات الواجهة العامة: التأكيد، الإشعارات، فرز وتصفية الجداول، تعبئة النوافذ المنبثقة */
(function () {
  "use strict";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  window.APP = window.APP || {};
  APP.csrf = csrf;

  // ---------- الإشعارات ----------
  APP.toast = function (message, type = "success") {
    const wrap = document.getElementById("toastWrap");
    if (!wrap) return alert(message);
    const icons = { success: "check-circle-fill", danger: "x-octagon-fill", warning: "exclamation-triangle-fill", info: "info-circle-fill" };
    const el = document.createElement("div");
    el.className = `toast align-items-center text-bg-${type === "danger" ? "danger" : type} border-0`;
    el.setAttribute("role", "alert");
    el.innerHTML = `<div class="d-flex"><div class="toast-body"><i class="bi bi-${icons[type] || icons.info} ms-2"></i></div>
      <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
    el.querySelector(".toast-body").append(document.createTextNode(message));
    wrap.appendChild(el);
    new bootstrap.Toast(el, { delay: type === "danger" ? 8000 : 4500 }).show();
    el.addEventListener("hidden.bs.toast", () => el.remove());
  };
  document.querySelectorAll("[data-flash]").forEach((n) => APP.toast(n.dataset.message, n.dataset.flash));

  // ---------- تأكيد العمليات الحساسة ----------
  const modalEl = document.getElementById("confirmModal");
  let pendingForm = null;
  if (modalEl) {
    const modal = new bootstrap.Modal(modalEl);
    const reasonWrap = modalEl.querySelector(".reason-wrap");
    const reasonInput = modalEl.querySelector("#confirmReason");
    document.addEventListener("submit", (e) => {
      const form = e.target;
      if (!form.matches("form[data-confirm]") || form.dataset.confirmed === "1") return;
      e.preventDefault();
      pendingForm = form;
      modalEl.querySelector(".confirm-message").textContent = form.dataset.confirm;
      const needReason = form.hasAttribute("data-reason");
      reasonWrap.classList.toggle("d-none", !needReason);
      reasonInput.value = "";
      reasonInput.placeholder = form.dataset.reason || "اكتب السبب";
      const btn = modalEl.querySelector("#confirmOk");
      btn.className = "btn " + (form.dataset.confirmClass || "btn-danger");
      modal.show();
      if (needReason) setTimeout(() => reasonInput.focus(), 300);
    });
    modalEl.querySelector("#confirmOk").addEventListener("click", () => {
      if (!pendingForm) return;
      if (pendingForm.hasAttribute("data-reason")) {
        const v = reasonInput.value.trim();
        if (v.length < 3) { reasonInput.classList.add("is-invalid"); return; }
        reasonInput.classList.remove("is-invalid");
        let hidden = pendingForm.querySelector('input[name="reason"]');
        if (!hidden) { hidden = document.createElement("input"); hidden.type = "hidden"; hidden.name = "reason"; pendingForm.appendChild(hidden); }
        hidden.value = v;
      }
      pendingForm.dataset.confirmed = "1";
      modal.hide();
      pendingForm.requestSubmit ? pendingForm.requestSubmit() : pendingForm.submit();
    });
  }

  // ---------- منع الإرسال المزدوج ----------
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (e.defaultPrevented || form.dataset.noLock !== undefined) return;
    if (form.dataset.submitting === "1") { e.preventDefault(); return; }
    form.dataset.submitting = "1";
    form.querySelectorAll('button[type="submit"], button:not([type])').forEach((b) => {
      b.disabled = true;
      b.dataset.orig = b.innerHTML;
      b.innerHTML = '<span class="spinner-border spinner-border-sm"></span> جارٍ الحفظ...';
    });
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-submitting]").forEach((f) => {
      delete f.dataset.submitting; delete f.dataset.confirmed;
      f.querySelectorAll("button[data-orig]").forEach((b) => { b.disabled = false; b.innerHTML = b.dataset.orig; });
    });
  });

  // ---------- تعبئة نماذج التعديل في النوافذ المنبثقة ----------
  document.addEventListener("show.bs.modal", (e) => {
    const trigger = e.relatedTarget;
    const modal = e.target;
    const form = modal.querySelector("form");
    if (!form || !trigger) return;
    const reset = trigger.dataset.fill === undefined;
    if (reset && form.dataset.keep === undefined) {
      form.reset();
      form.querySelectorAll('input[type="hidden"][data-clear]').forEach((h) => (h.value = ""));
    }
    if (trigger.dataset.title) {
      const t = modal.querySelector(".modal-title");
      if (t) t.textContent = trigger.dataset.title;
    }
    modal.querySelectorAll("[data-show-new]").forEach((el) => el.classList.toggle("d-none", !reset));
    if (!reset) {
      const data = JSON.parse(trigger.dataset.fill || "{}");
      Object.entries(data).forEach(([k, v]) => {
        const field = form.elements[k];
        if (!field) return;
        if (field.type === "checkbox") field.checked = !!v && v !== "0";
        else field.value = v ?? "";
      });
    }
    const tokenField = form.querySelector('input[name="request_token"]');
    if (tokenField) tokenField.value = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now() + Math.random())).replace(/-/g, "");
  });

  // ---------- فرز الجداول ----------
  function cellValue(td) {
    const raw = (td?.dataset.sort ?? td?.textContent ?? "").trim().replace(/,/g, "");
    const n = parseFloat(raw);
    return isNaN(n) || !/^-?[\d.]+$/.test(raw) ? raw : n;
  }
  document.querySelectorAll("table.table-sortable thead th:not(.no-sort)").forEach((th) => {
    th.classList.add("sortable");
    th.addEventListener("click", () => {
      const table = th.closest("table");
      const tbody = table.tBodies[0];
      const idx = [...th.parentNode.children].indexOf(th);
      const asc = !th.classList.contains("sort-asc");
      table.querySelectorAll("th").forEach((h) => h.classList.remove("sort-asc", "sort-desc"));
      th.classList.add(asc ? "sort-asc" : "sort-desc");
      const rows = [...tbody.rows].filter((r) => !r.classList.contains("empty-row"));
      rows.sort((a, b) => {
        const x = cellValue(a.cells[idx]), y = cellValue(b.cells[idx]);
        if (typeof x === "number" && typeof y === "number") return asc ? x - y : y - x;
        return asc ? String(x).localeCompare(String(y), "ar") : String(y).localeCompare(String(x), "ar");
      });
      rows.forEach((r) => tbody.appendChild(r));
    });
  });

  // ---------- تصفية سريعة ----------
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    const table = document.querySelector(input.dataset.tableFilter);
    if (!table) return;
    input.addEventListener("input", () => {
      const term = input.value.trim().toLowerCase();
      [...table.tBodies[0].rows].forEach((r) => {
        r.style.display = !term || r.textContent.toLowerCase().includes(term) ? "" : "none";
      });
    });
  });

  // ---------- القائمة الجانبية في الهاتف ----------
  document.querySelectorAll("[data-toggle-sidebar]").forEach((b) =>
    b.addEventListener("click", () => document.body.classList.toggle("sidebar-open")));

  // ---------- طلبات JSON ----------
  APP.postJSON = async function (url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, Accept: "application/json" },
      body: JSON.stringify(body),
    });
    let data = {};
    try { data = await res.json(); } catch (_) { data = { ok: false, error: "استجابة غير متوقعة من الخادم" }; }
    if (!res.ok && data.ok === undefined) data.ok = false;
    return data;
  };

  APP.fmt = (n) => Number(n || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  // ---------- ألوان الرسوم البيانية ----------
  APP.palette = ["#1f4e79", "#0e9f8e", "#e0a100", "#c0392b", "#6a3fc1", "#2f80c8", "#7f8c8d", "#d35400"];
  if (window.Chart) {
    Chart.defaults.font.family = "Cairo, Tahoma, sans-serif";
    Chart.defaults.color = "#4b5866";
    Chart.defaults.plugins.legend.rtl = true;
    Chart.defaults.plugins.tooltip.rtl = true;
  }
  APP.renderChart = function (canvas, spec) {
    if (!canvas || !window.Chart) return null;
    const type = spec.type || "bar";
    const datasets = spec.datasets.map((d, i) => {
      const color = d.color || APP.palette[i % APP.palette.length];
      const base = { ...d, borderWidth: type === "line" ? 2.5 : 0, borderRadius: type === "bar" ? 6 : 0 };
      if (type === "doughnut" || type === "pie") return { ...base, backgroundColor: spec.labels.map((_, j) => APP.palette[j % APP.palette.length]) };
      return { ...base, backgroundColor: type === "line" ? color + "22" : color, borderColor: color, tension: 0.35, fill: type === "line" && i === 0, pointRadius: type === "line" ? 2 : 0 };
    });
    return new Chart(canvas, {
      type, data: { labels: spec.labels, datasets },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
        scales: type === "doughnut" || type === "pie" ? {} : { y: { beginAtZero: true, ticks: { callback: (v) => Number(v).toLocaleString("en-US") } }, x: { grid: { display: false } } },
      },
    });
  };
})();
