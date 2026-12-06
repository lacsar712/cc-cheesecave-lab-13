/* 奶酪成熟窖 · 出窖封箱 / 出厂作废闭环页
 * 契约：列表读 /api/credit/crates-view（带 credit_state/missing）；
 * 详情读 /api/crates/{id}/void-detail（写明缺冲销/缺恢复）；
 * 甲案作废 POST /api/crates/{id}/void {mode:'alpha'} —— 400 VOID_INCOMPLETE 带 missing；
 * 乙案意图 {mode:'beta'}；残废补正 POST /api/crates/{id}/repair；意图升正 /api/credit/intents/{iid}/promote。
 */
(function () {
  const title = "出窖封箱";
  const api = "/api/crates";
  let selectedId = null;
  let lastView = [];

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function canWrite() { return !!(CC.user && CC.user.role === "dispatcher"); }

  const STATE_META = {
    closed: { cls: "ok", label: "齐套闭环" },
    crippled: { cls: "err", label: "残废·缺证" },
    intent_pending: { cls: "warn", label: "乙案待升正" },
    active: { cls: "", label: "在链" }
  };
  function stateBadge(state) {
    const m = STATE_META[state] || { cls: "", label: state || "未知" };
    return `<span class="chip ${m.cls}">${esc(m.label)}</span>`;
  }
  function missingChips(missing) {
    if (!missing || !missing.length) return '<span class="muted">—</span>';
    return missing.map((m) => `<span class="chip err">${esc(m)}</span>`).join(" ");
  }

  // ---------- 出厂灯 ----------
  async function loadLight() {
    const box = document.getElementById("light-strip");
    try {
      const light = await CC.get("/api/credit/light");
      const tone = light.tone || (light.ok ? "green" : "red");
      const reds = (light.red || []).slice(0, 6).map((x) =>
        `<li><span class="chip err">${esc(x.crate_no)}</span> ${missingChips(x.missing)}`
      ).join("");
      box.innerHTML =
        `<div class="light-banner light-${tone}">
           <div class="light-title">${light.ok ? "🟢 出厂灯绿：作废闭环齐套" : "🔴 出厂灯红：存在残废，禁止出厂"}</div>
           <div class="muted">${esc(light.summary_zh || "")}</div>
           <div class="light-counts">
             <span class="chip ok">齐套 ${(light.green || []).length}</span>
             <span class="chip err">红项 ${(light.red || []).length}</span>
             <span class="chip warn">琥珀 ${(light.amber || []).length}</span>
           </div>
           ${reds ? `<ul class="light-red-list">${reds}</ul>` : ""}
         </div>`;
    } catch (e) {
      box.innerHTML = `<span class="muted">灯号加载失败：${esc(e.message || e)}</span>`;
    }
  }

  // ---------- 信用列表 ----------
  async function loadView(selectId) {
    const box = document.getElementById("credit-table");
    box.innerHTML = '<p class="muted">加载中…</p>';
    const rows = await CC.get("/api/credit/crates-view");
    lastView = rows || [];
    if (!lastView.length) {
      box.innerHTML = '<p class="muted">暂无木箱记录。可在下方「本工序写入」签发木箱。</p>';
      return;
    }
    const disabled = canWrite() ? "" : " disabled";
    const trs = lastView.map((r) => {
      const id = r.seal_id ?? r.id;
      let actions = `<button type="button" class="btn-mini" data-act="detail" data-id="${id}">详情</button>`;
      if (r.credit_state === "active") {
        actions += `<button type="button" class="btn-mini btn-danger" data-act="alpha" data-id="${id}"${disabled}>甲案作废</button>`;
        actions += `<button type="button" class="btn-mini btn-beta" data-act="beta" data-id="${id}"${disabled}>乙案意图</button>`;
      } else if (r.credit_state === "crippled") {
        actions += `<button type="button" class="btn-mini btn-danger" data-act="repair" data-id="${id}"${disabled}>残废补正</button>`;
      } else if (r.credit_state === "intent_pending" && r.intent_id) {
        actions += `<button type="button" class="btn-mini btn-beta" data-act="promote" data-iid="${r.intent_id}" data-id="${id}"${disabled}>意图升正</button>`;
      }
      return `<tr data-row-id="${id}" class="${id === selectedId ? "row-selected" : ""}">
        <td class="mono">${esc(r.crate_no)}<div class="muted">id=${esc(id)}</div></td>
        <td class="mono">${esc(r.ripen_no || "—")}</td>
        <td class="mono">${esc(r.rack_no || "断链")}<div class="muted">架态=${esc(r.rack_status || "—")}</div></td>
        <td>${esc(r.seal_status || "—")}</td>
        <td>${stateBadge(r.credit_state)}</td>
        <td>${missingChips(r.missing)}</td>
        <td class="mono">${esc(r.reversal_no || "无")}</td>
        <td class="mono">${esc(r.release_no || "无")}</td>
        <td class="action-cell">${actions}</td>
      </tr>`;
    }).join("");
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>木箱</th><th>熟成单</th><th>窖位</th><th>签态</th><th>信用态</th><th>缺项</th><th>正式冲销票</th><th>可出凭证</th><th>操作</th>
    </tr></thead><tbody>${trs}</tbody></table>`;
    if (selectId != null) await selectRow(selectId, true);
  }

  // ---------- 详情 ----------
  function detailFeedback(html) {
    let fb = document.getElementById("detail-feedback");
    if (!fb) {
      fb = document.createElement("div");
      fb.id = "detail-feedback";
      document.getElementById("void-detail-card").appendChild(fb);
    }
    fb.innerHTML = html || "";
  }

  function renderDetail(d) {
    selectedId = d.crate.id;
    const c = d.crate;
    const isCrippled = d.state === "crippled";
    const isClosed = d.state === "closed";
    const isPending = d.state === "intent_pending";
    const reject = isCrippled
      ? `<div class="reject-box">
          <strong>⚠ 作废未立 / 残废记录：${missingChips(d.missing)}</strong>
          <ul class="reason-list">${(d.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
          <div class="muted">此时点「甲案作废」将被 400 拒入并整笔回滚：正式冲销票 0 张、窖位仍锁扣；请走「残废补正」或复核附页补证。</div>
        </div>`
      : "";
    const rev = d.reversal
      ? `<li>冲销票：<span class="mono">${esc(d.reversal.reversal_no)}</span>（${esc(d.reversal.status)}，${esc(d.reversal.actor || "")}，${esc(d.reversal.created_at || "")}）${d.reversal.reason ? "｜" + esc(d.reversal.reason) : ""}</li>`
      : `<li class="gap-line">冲销票：<strong>无正式冲销票</strong> —— 收奶页 /api/milks/reversal-set 读不到该笔</li>`;
    const rel = d.release
      ? `<li>可出凭证：<span class="mono">${esc(d.release.release_no)}</span>（${esc(d.release.status)}，窖位 ${esc(d.release.rack_no)}）</li>`
      : `<li class="gap-line">可出凭证：<strong>无 rack_release</strong></li>`;
    const rack = d.rack
      ? `<li>窖位：<span class="mono">${esc(d.rack.rack_no)}</span> 状态 <span class="chip ${d.rack.status === "可出" ? "ok" : "warn"}">${esc(d.rack.status)}</span>${d.rack.note ? "｜" + esc(d.rack.note) : ""}</li>`
      : `<li class="gap-line">窖位：链断裂，解析不到 cave_rack（缺恢复）</li>`;
    const intent = d.intent
      ? `<li>乙案意图：<span class="mono">${esc(d.intent.intent_no)}</span> <span class="chip warn">${esc(d.intent.status)}</span>${d.intent.note ? "｜" + esc(d.intent.note) : ""}</li>`
      : "";
    document.getElementById("void-detail").innerHTML =
      `<div class="detail-head">
         <h3 class="mono">${esc(c.crate_no)}</h3> ${stateBadge(d.state)}
         <span class="muted">seal id=${esc(c.id)} · 箱码 ${esc(c.box_code)}</span>
       </div>
       ${reject}
       <ul class="detail-list">
         <li>签态：<span class="chip ${c.status === "已作废" ? "err" : "ok"}">${esc(c.status)}</span> 操作人 ${esc(c.actor || "—")} 时间 ${esc(c.updated_at || "")}${c.note ? "｜备注：" + esc(c.note) : ""}</li>
         ${rev}${rel}${rack}${intent}
       </ul>`;
    const actions = document.getElementById("void-actions");
    actions.classList.remove("hidden");
    // 补正按钮仅残废态出现；只读账号由 common.boot 统一禁用 [data-write-only] 内控件
    document.getElementById("btn-repair").classList.toggle("hidden", !isCrippled);
    const alphaBtn = document.getElementById("btn-alpha-void");
    alphaBtn.disabled = !canWrite() || isClosed;
    alphaBtn.title = isClosed ? "已闭环，重复作废会争用冲突" : "";
    document.getElementById("btn-beta-intent").disabled = !canWrite() || isClosed || isPending;
    document.getElementById("btn-repair").disabled = !canWrite();
    // 注意：不在此清空 #detail-feedback —— 作废被拒后重载详情会抹掉结构化拒因框；
    // 反馈框只在主动切换行（selectRow）或成功刷新链路中清除。
    // 高亮行
    document.querySelectorAll("#credit-table tr[data-row-id]").forEach((tr) =>
      tr.classList.toggle("row-selected", Number(tr.dataset.rowId) === selectedId));
  }

  async function selectRow(id, silent) {
    selectedId = id;
    detailFeedback(""); // 主动切换木箱时清掉上一笔的实时拒因/结果
    try {
      const d = await CC.get(`/api/crates/${id}/void-detail`);
      renderDetail(d);
      if (!silent) document.getElementById("void-detail-card").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      CC.flash("详情加载失败：" + (e.message || e), true);
    }
  }

  function renderRejection(data, status) {
    const missing = data.missing || [];
    detailFeedback(
      `<div class="reject-box reject-live">
        <strong>⛔ 作废被拒（HTTP ${status} · ${esc(data.code || "ERROR")}）—— 废不立</strong>
        <div>${esc(data.error || "请求被拒")}</div>
        ${missing.length ? `<div class="reject-missing">拒因缺项：${missingChips(missing)}</div>` : ""}
        <div class="muted">甲案为单事务：熄签 / 冲销票 / 可出凭证 / 架恢复任一步失败即整笔回滚，正式零增；窖位仍锁扣，收奶冲销集合为空。</div>
      </div>`
    );
  }

  async function refreshAll(keepSelection) {
    await Promise.all([loadView(keepSelection ? selectedId : null), loadLight(), loadProgress(), loadSummary()]);
    if (keepSelection && selectedId) {
      try { renderDetail(await CC.get(`/api/crates/${selectedId}/void-detail`)); } catch (_) {}
    }
  }

  async function doAlphaVoid() {
    if (!selectedId) return;
    const reason = document.getElementById("void-reason").value.trim();
    const btn = document.getElementById("btn-alpha-void");
    btn.disabled = true;
    try {
      const res = await CC.postRaw(`/api/crates/${selectedId}/void`, { mode: "alpha", reason });
      if (!res.ok) {
        renderRejection(res.data, res.status);
        CC.flash(res.data.error || "甲案作废被拒（缺证不齐，已整笔回滚）", true);
        await loadView(); // 只重载列表；保留详情面板与实时拒因框，不触发 selectRow 清空
        return;
      }
      const d = res.data;
      CC.flash(`甲案作废闭环成立：${d.item.crate_no}｜冲销 ${d.reversal.reversal_no}｜凭证 ${d.release.release_no}｜窖位 ${d.rack.rack_no} 已恢复可出`, false);
      document.getElementById("void-reason").value = "";
      await refreshAll(true);
    } catch (e) {
      CC.flash(e.message || String(e), true);
    } finally {
      btn.disabled = !canWrite();
    }
  }

  async function doBetaIntent() {
    if (!selectedId) return;
    const reason = document.getElementById("void-reason").value.trim();
    const btn = document.getElementById("btn-beta-intent");
    btn.disabled = true;
    try {
      const res = await CC.postRaw(`/api/crates/${selectedId}/void`, { mode: "beta", reason });
      if (!res.ok) {
        renderRejection(res.data, res.status);
        CC.flash(res.data.error || "乙案意图登记被拒", true);
        await loadView(); // 保留结构化拒因框
        return;
      }
      CC.flash(`乙案作废意图已快照入表并沉审计（${res.data.intent.intent_no}，待升正）；正式三表零改，可在复核附页升正`, false);
      document.getElementById("void-reason").value = "";
      await refreshAll(true);
    } catch (e) {
      CC.flash(e.message || String(e), true);
    } finally {
      btn.disabled = !canWrite();
    }
  }

  async function doRepair(id) {
    const target = id || selectedId;
    if (!target) return;
    try {
      const res = await CC.postRaw(`/api/crates/${target}/repair`, {});
      if (!res.ok) {
        renderRejection(res.data, res.status);
        CC.flash(res.data.error || "补正被拒", true);
        return;
      }
      CC.flash(`残废补正完成：补开冲销 ${res.data.reversal.reversal_no}、凭证 ${res.data.release.release_no}，窖位恢复可出`, false);
      await refreshAll(true);
    } catch (e) {
      CC.flash(e.message || String(e), true);
    }
  }

  async function doPromote(intentId) {
    try {
      const res = await CC.postRaw(`/api/credit/intents/${intentId}/promote`, {});
      if (!res.ok) {
        CC.flash(res.data.error || "升正被拒", true);
        return;
      }
      CC.flash(`意图 ${res.data.intent.intent_no} 已升正：三齐同事务补齐，出厂灯转绿`, false);
      await refreshAll(true);
    } catch (e) {
      CC.flash(e.message || String(e), true);
    }
  }

  // ---------- 冲销进度摘要 ----------
  async function loadProgress() {
    const box = document.getElementById("credit-progress");
    const mini = document.getElementById("reversal-mini");
    try {
      const b = await CC.get("/api/credit/review");
      box.innerHTML =
        `<div class="stat-tile"><div class="stat-num">${b.reversal_total}</div><div class="stat-label">正式冲销票</div></div>` +
        `<div class="stat-tile"><div class="stat-num">${b.closed_total}</div><div class="stat-label">齐套闭环木箱</div></div>` +
        `<div class="stat-tile stat-warn"><div class="stat-num">${b.pending_intent_total}</div><div class="stat-label">乙案待升正意图</div></div>` +
        `<div class="stat-tile stat-err"><div class="stat-num">${b.crippled_total}</div><div class="stat-label">残废缺证（归档）</div></div>` +
        `<div class="stat-meta muted">生成于 ${esc(b.generated_at || "")} · <a href="/review.html">复核附页对冲销进度 →</a></div>`;
      const revs = (b.reversals || []).slice(0, 8);
      mini.innerHTML = revs.length
        ? `<table class="mini-table"><thead><tr><th>冲销票</th><th>木箱</th><th>窖位</th><th>状态</th><th>操作人</th><th>时间</th></tr></thead><tbody>` +
          revs.map((r) => `<tr><td class="mono">${esc(r.reversal_no)}</td><td class="mono">${esc(r.crate_no)}</td><td class="mono">${esc(r.rack_no || "—")}</td><td><span class="chip ok">${esc(r.status)}</span></td><td>${esc(r.actor || "—")}</td><td class="mono">${esc(r.created_at || "")}</td></tr>`).join("") +
          `</tbody></table>`
        : '<p class="muted">冲销票为空：收奶页冲销集合当前读不到任何出厂作废冲销。</p>';
    } catch (e) {
      box.innerHTML = `<span class="muted">冲销进度加载失败：${esc(e.message || e)}</span>`;
    }
  }

  async function loadSummary() {
    try {
      const sum = await CC.get(api + "/summary");
      document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    } catch (_) {}
  }

  // ---------- 事件绑定 ----------
  function bind() {
    CC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refreshAll(true).catch((e) => CC.flash(e, true));
    document.getElementById("btn-light-refresh").onclick = () => loadLight().catch((e) => CC.flash(e, true));

    document.getElementById("credit-table").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button[data-act]");
      if (!btn || btn.disabled) return;
      const act = btn.dataset.act;
      const id = Number(btn.dataset.id);
      if (act === "detail") { await selectRow(id); return; }
      if (act === "alpha") { selectedId = id; await selectRow(id, true); await doAlphaVoid(); return; }
      if (act === "beta") { selectedId = id; await selectRow(id, true); await doBetaIntent(); return; }
      if (act === "repair") { await doRepair(id); return; }
      if (act === "promote") { await doPromote(Number(btn.dataset.iid)); return; }
    });

    document.getElementById("btn-alpha-void").onclick = () => doAlphaVoid().catch((e) => CC.flash(e, true));
    document.getElementById("btn-beta-intent").onclick = () => doBetaIntent().catch((e) => CC.flash(e, true));
    document.getElementById("btn-repair").onclick = () => doRepair().catch((e) => CC.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await CC.post(api, body);
        CC.flash(title + "新木箱已签发写入", false);
        e.target.reset();
        await refreshAll(false);
      } catch (ex) { CC.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await CC.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        CC.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { CC.flash(ex, true); }
    };
  }

  async function start() {
    bind();
    await CC.boot(title);
    await Promise.all([loadView(), loadLight(), loadProgress(), loadSummary()]);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => start().catch((e) => CC.flash(e, true)));
  else start().catch((e) => CC.flash(e, true));
})();
