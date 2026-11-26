/* 直播运营智能分析 —— 原生 JS，无框架、无构建、无 CDN */
(function () {
  "use strict";

  const token = () => localStorage.getItem("liveops_token") || "";
  const $ = (id) => document.getElementById(id);

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const money = (v) => {
    const n = Number(v || 0);
    return Math.abs(n) >= 10000 ? (n / 10000).toFixed(2) + " 万" : n.toFixed(0) + " 元";
  };
  const pct = (v, d) => (Number(v || 0) * 100).toFixed(d === undefined ? 1 : d) + "%";

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    if (token()) opts.headers["X-Auth-Token"] = token();
    if (opts.body && !opts.headers["Content-Type"]) {
      opts.headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, opts);
    const type = resp.headers.get("Content-Type") || "";
    if (resp.status === 401) {
      $("authBox").classList.remove("hidden");
      throw new Error("需要 token");
    }
    const payload = type.includes("json") ? await resp.json() : await resp.text();
    if (!resp.ok) {
      const message = payload && payload.error ? payload.error.message : String(payload);
      throw new Error(message);
    }
    return payload;
  }

  /* ---------------- 场次列表 ---------------- */
  async function loadSessions() {
    const data = await api("/api/sessions");
    const body = $("sessionsBody");
    body.innerHTML = "";
    $("emptyHint").classList.toggle("hidden", data.sessions.length > 0);

    data.sessions.forEach((s) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, s.session_id));
      tr.appendChild(el("td", null, String(s.started_at).slice(5, 16)));
      tr.appendChild(el("td", null, s.minutes + " 分"));
      tr.appendChild(el("td", null, money(s.gmv)));
      tr.appendChild(el("td", null, money(s.net_gmv)));
      tr.appendChild(el("td", null, pct(s.refund_rate)));
      tr.appendChild(el("td", null, Number(s.uv_value).toFixed(2)));
      tr.appendChild(el("td", null, String(s.orders)));
      tr.addEventListener("click", () => loadDetail(s.session_id));
      body.appendChild(tr);
    });
  }

  /* ---------------- 场次详情 ---------------- */
  async function loadDetail(sessionId) {
    const data = await api("/api/review/" + encodeURIComponent(sessionId));
    const m = data.metrics;
    $("detail").classList.remove("hidden");
    $("detailTitle").textContent = "场次详情 · " + data.session.session_id;
    $("reportLink").href = "/api/report/" + encodeURIComponent(sessionId) + ".html";
    $("csvLink").href = "/api/export/" + encodeURIComponent(sessionId) + ".csv";

    // KPI
    const kpis = [
      ["GMV", money(m.gmv), ""],
      ["净成交", money(m.net_gmv), "退款 " + money(m.refund)],
      ["订单数", m.orders, ""],
      ["客单价", money(m.avg_order_value), ""],
      ["UV 价值", Number(m.uv_value).toFixed(2) + " 元", "UV " + m.uv],
      ["转化率", pct(m.conversion_rate, 2), ""],
      ["退款率", pct(m.refund_rate), ""],
      ["时均 GMV", Number(m.gmv_per_hour).toFixed(0) + " 元/时", m.minutes + " 分钟"],
    ];
    const kpiBox = $("kpis");
    kpiBox.innerHTML = "";
    kpis.forEach(([label, value, note]) => {
      const card = el("div", { class: "kpi" });
      card.appendChild(el("div", { class: "label" }, label));
      card.appendChild(el("div", { class: "value" }, String(value)));
      if (note) card.appendChild(el("div", { class: "sub" }, note));
      kpiBox.appendChild(card);
    });

    // 归因
    const attrBox = $("attribution");
    attrBox.innerHTML = "";
    attrBox.appendChild(el("p", null, data.attribution_summary));
    const factors = (data.attribution && data.attribution.factors) || [];
    if (factors.length) {
      const peak = Math.max.apply(null, factors.map((f) => Math.abs(f.contrib_pt))) || 1;
      factors.forEach((f) => {
        const row = el("div", { class: "bar-row" });
        row.appendChild(el("div", { class: "bar-label" }, f.label));
        const track = el("div", { class: "bar-track" });
        const fill = el("div", { class: "bar-fill" + (f.contrib_pt < 0 ? " neg" : "") });
        fill.style.width = (Math.abs(f.contrib_pt) / peak) * 100 + "%";
        track.appendChild(fill);
        row.appendChild(track);
        row.appendChild(el("div", { class: "bar-value" },
          (f.contrib_pt >= 0 ? "+" : "") + f.contrib_pt.toFixed(1) + "pt"));
        attrBox.appendChild(row);
      });
      attrBox.appendChild(el("p", { class: "sub" },
        "算法：" + data.attribution.method +
        (data.attribution.base ? "｜基准：" + data.attribution.base : "")));
    }

    // 诊断
    const findBox = $("findings");
    findBox.innerHTML = "";
    if (!data.findings.length) findBox.appendChild(el("p", { class: "sub" }, "没有触发规则"));
    data.findings.forEach((f) => {
      const box = el("div", { class: "diag " + f.level });
      const tag = el("span", { class: "tag " + f.level },
        { risk: "风险", warn: "注意", good: "健康" }[f.level] || f.level);
      box.appendChild(tag);
      box.appendChild(el("span", { class: "title" }, f.title));
      box.appendChild(el("div", { class: "detail" }, f.detail));
      box.appendChild(el("div", { class: "action" }, f.action));
      findBox.appendChild(box);
    });

    // 排品
    const planBox = $("assortment");
    planBox.innerHTML = "";
    const plan = data.assortment || {};
    if (!plan.picks || !plan.picks.length) {
      planBox.appendChild(el("div", { class: "note" },
        "当前约束下排不出可行货盘：" + ((plan.violations || []).join("；") || "无数据")));
    } else {
      const table = el("table");
      const head = el("thead");
      const headRow = el("tr");
      ["顺序", "商品", "价格带", "类目", "退款率", "占比", "理由"].forEach((h) =>
        headRow.appendChild(el("th", null, h)));
      head.appendChild(headRow);
      table.appendChild(head);
      const tbody = el("tbody");
      plan.picks.forEach((p) => {
        const tr = el("tr");
        [p.order, p.name, p.band, p.category, pct(p.refund_rate), Math.round(p.share * 100) + "%", p.reason]
          .forEach((v) => tr.appendChild(el("td", null, String(v))));
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      planBox.appendChild(table);
      if (plan.violations && plan.violations.length) {
        planBox.appendChild(el("div", { class: "note" }, "约束提示：" + plan.violations.join("；")));
      }
    }

    // 话术
    const auditBox = $("scriptAudit");
    auditBox.innerHTML = "";
    const audit = data.script_audit || {};
    if (audit.score === null || audit.score === undefined) {
      auditBox.appendChild(el("p", { class: "sub" }, (audit.suggestions || []).join("；")));
    } else {
      auditBox.appendChild(el("p", null, "话术评分：" + audit.score + " / 100"));
      if (audit.banned && audit.banned.length) {
        const warn = el("div", { class: "diag risk" });
        warn.appendChild(el("span", { class: "tag risk" }, "合规"));
        warn.appendChild(el("span", { class: "title" }, "出现绝对化用语：" + audit.banned.join("、")));
        warn.appendChild(el("div", { class: "detail" },
          "直播中说这类词属于广告法违规，可能被举报罚款"));
        auditBox.appendChild(warn);
      }
      if (audit.suggestions && audit.suggestions.length) {
        const ul = el("ul");
        audit.suggestions.forEach((tip) => ul.appendChild(el("li", null, tip)));
        auditBox.appendChild(ul);
      }
    }
  }

  /* ---------------- 导入 ---------------- */
  function bindImport() {
    $("upload").addEventListener("click", async () => {
      const file = $("file").files[0];
      const kind = $("kind").value;
      if (!file) { $("uploadResult").textContent = "先选一个 CSV 文件"; return; }
      $("uploadResult").textContent = "导入中…";
      try {
        const text = await file.text();
        const result = await api("/api/import", {
          method: "POST",
          body: JSON.stringify({ kind: kind, filename: file.name, content: text }),
        });
        $("uploadResult").textContent =
          "✓ " + result.kind + " 共 " + result.rows + " 行，新增 " + result.inserted +
          "，更新 " + result.updated;
        await loadSessions();
      } catch (err) {
        $("uploadResult").textContent = "✗ " + err.message;
      }
    });
  }

  /* ---------------- 话术体检 ---------------- */
  function bindAudit() {
    $("auditBtn").addEventListener("click", async () => {
      const text = $("auditText").value.trim();
      if (!text) { $("auditResult").textContent = "先粘贴一段话术"; return; }
      try {
        const result = await api("/api/audit/script", {
          method: "POST",
          body: JSON.stringify({ text: text }),
        });
        const banned = result.banned.length ? "｜违规词：" + result.banned.join("、") : "";
        $("auditResult").textContent = "评分 " + result.score + " / 100" + banned;
      } catch (err) {
        $("auditResult").textContent = "✗ " + err.message;
      }
    });
  }

  function bindToken() {
    $("tokenSave").addEventListener("click", () => {
      localStorage.setItem("liveops_token", $("tokenInput").value.trim());
      $("authBox").classList.add("hidden");
      boot();
    });
  }

  async function boot() {
    try {
      const health = await api("/api/health");
      $("health").textContent = "v" + health.version + "｜场次 " + health.sessions +
        "｜订单 " + health.orders;
      await loadSessions();
    } catch (err) {
      $("health").textContent = "连接失败：" + err.message;
    }
  }

  bindImport();
  bindAudit();
  bindToken();
  boot();
})();
