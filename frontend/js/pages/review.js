/* 奶酪成熟窖 · 复核附页（冲销进度 / 跨表对账 / 乙案升正 / 残废归档补正） */
(function () {
  const title = "复核附页 · 冲销进度";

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
  function badge(state) {
    const m = STATE_META[state] || { cls: "", label: state || "未知" };
    return `<span class="chip ${m.cls}">${esc(m.label)}</span>`;
  }
  function missingChips(missing) {
    if (!missing || !missing.length) return '<span class="muted">—</span>';
    return missing.map((m) => `<span class="chip err">${esc(m)}</span>`).join(" ");
  }
  function miniBtn(label, act, attrs, disabled, cls) {
    return `<button type="button" class="btn-mini ${cls || ""}" data-act="${act}" ${attrs}${disabled ? " disabled" : ""}>${esc(label)}</button>`;
  }
  function empty(text) { return `<p class="muted">${esc(text)}</p>`; }

  function renderLight(light) {
    const box = document.getElementById("light-strip");
    if (!light) { box.innerHTML = ""; return; }
    const tone = light.tone || (light.ok ? "green" : "red");
    box.innerHTML =
      `<div class="light-banner light-${tone}">
        <div class="light-title">${light.ok ? "🟢 出厂灯绿" : "🔴 出厂灯红：残废不得当齐套绿"}</div>
        <div class="muted">${esc(light.summary_zh || "")}</div>
        <div class="light-counts">
          <span class="chip ok">齐套 ${(light.green || []).length}</span>
          <span class="chip err">红项 ${(light.red || []).length}</span>
          <span class="chip warn">琥珀 ${(light.amber || []).length}</span>
        </div>
      </div>`;
  }

  function renderOverview(b) {
    document.getElementById("overview").innerHTML =
      `<div class="stat-tile"><div class="stat-num">${b.reversal_total}</div><div class="stat-label">正式冲销票</div></div>` +
      `<div class="stat-tile"><div class="stat-num">${b.closed_total}</div><div class="stat-label">齐套闭环</div></div>` +
      `<div class="stat-tile stat-warn"><div class="stat-num">${b.intent_total}</div><div class="stat-label">意图总数（待升正 ${b.pending_intent_total}）</div></div>` +
      `<div class="stat-tile stat-err"><div class="stat-num">${b.crippled_total}</div><div class="stat-label">残废差异</div></div>` +
      `<div class="stat-meta muted">生成于 ${esc(b.generated_at || "")}</div>`;
  }

  function renderDiscrepancies(b) {
    const box = document.getElementById("discrepancies");
    const ds = (b.reconcile && b.reconcile.discrepancies) || b.archive || [];
    if (!ds.length) { box.innerHTML = '<div class="ok-box">✅ 无残废差异：所有已熄签木箱均三齐，出厂灯绿。</div>'; return; }
    const disabled = canWrite() ? "" : " disabled";
    box.innerHTML =
      `<table class="credit-table"><thead><tr><th>木箱</th><th>签态</th><th>架态</th><th>缺项（拒因）</th><th>冲销票</th><th>操作</th></tr></thead><tbody>` +
      ds.map((d) => `<tr>
        <td class="mono">${esc(d.crate_no)}<div class="muted">seal id=${esc(d.seal_id)}</div></td>
        <td>${esc(d.seal_status || "—")}</td>
        <td>${esc(d.rack_status || "断链")}</td>
        <td>${missingChips(d.missing)}</td>
        <td class="mono">${esc(d.reversal_no || "无")}</td>
        <td class="action-cell">${miniBtn("同事务补正", "repair", `data-id="${esc(d.seal_id)}"`, !canWrite(), "btn-danger")}</td>
      </tr>`).join("") +
      `</tbody></table><p class="muted">补正将在单事务内补开正式冲销票、写架可出凭证并把窖位恢复「可出」；失败整笔回滚。${disabled ? " 当前为只读账号（observer），写按钮已禁用。" : ""}</p>`;
  }

  function renderReconcile(b) {
    const rows = (b.reconcile && b.reconcile.rows) || [];
    const box = document.getElementById("reconcile-table");
    if (!rows.length) { box.innerHTML = empty("对账联查暂无木箱行。"); return; }
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>木箱</th><th>熟成</th><th>窖位/架态</th><th>签态</th><th>信用态</th><th>缺项</th>
      <th>冲销票</th><th>凭证</th><th>意图</th>
    </tr></thead><tbody>` +
      rows.map((r) => `<tr class="${r.state === "crippled" ? "row-crippled" : ""}">
        <td class="mono">${esc(r.crate_no)}</td>
        <td class="mono">${esc(r.ripen_no || "—")}</td>
        <td class="mono">${esc(r.rack_no || "—")} / ${esc(r.rack_status || "—")}</td>
        <td>${esc(r.seal_status || "—")}</td>
        <td>${badge(r.state)}</td>
        <td>${missingChips(r.missing)}</td>
        <td class="mono">${esc(r.reversal_no || "无")}${r.reversal_status && r.reversal_status !== "正式" ? "（" + esc(r.reversal_status) + "）" : ""}</td>
        <td class="mono">${esc(r.release_no || "无")}</td>
        <td class="mono">${r.intent_no ? esc(r.intent_no) + "（" + esc(r.intent_status || "") + "）" : "—"}</td>
      </tr>`).join("") + `</tbody></table>`;
  }

  function renderReversals(b) {
    const rows = b.reversals || [];
    const box = document.getElementById("reversals-table");
    if (!rows.length) { box.innerHTML = '<p class="muted">冲销票为空 —— 收奶页「收奶侧冲销集合」同样为空（只读正式票）。</p>'; return; }
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>冲销票号</th><th>木箱</th><th>熟成</th><th>窖位</th><th>奶罐</th><th>类别/状态</th><th>操作人</th><th>原因</th><th>时间</th>
    </tr></thead><tbody>` +
      rows.map((r) => `<tr>
        <td class="mono">${esc(r.reversal_no)}</td>
        <td class="mono">${esc(r.crate_no)}</td>
        <td class="mono">${esc(r.ripen_no || "—")}</td>
        <td class="mono">${esc(r.rack_no || "—")}</td>
        <td class="mono">${esc(r.tank_no || "—")}</td>
        <td>${esc(r.kind || "")} <span class="chip ok">${esc(r.status)}</span></td>
        <td>${esc(r.actor || "—")}</td>
        <td>${esc(r.reason || "—")}</td>
        <td class="mono">${esc(r.created_at || "")}</td>
      </tr>`).join("") + `</tbody></table>`;
  }

  function renderIntents(b) {
    const rows = b.intents || [];
    const box = document.getElementById("intents-table");
    if (!rows.length) { box.innerHTML = empty("暂无乙案作废意图。可在出窖封箱页对在链木箱登记意图。"); return; }
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>意图号</th><th>木箱</th><th>缺口</th><th>状态</th><th>登记人/时间</th><th>备注</th><th>快照</th><th>操作</th>
    </tr></thead><tbody>` +
      rows.map((i) => {
        let payloadPretty = "";
        try { payloadPretty = JSON.stringify(JSON.parse(i.payload || "{}"), null, 2); }
        catch (_) { payloadPretty = i.payload || ""; }
        const pending = i.status === "待升正";
        const ops = pending
          ? miniBtn("升正（同事务三齐）", "promote", `data-iid="${esc(i.id)}"`, !canWrite(), "btn-beta")
          : '<span class="muted">已升正</span>';
        return `<tr>
          <td class="mono">${esc(i.intent_no)}</td>
          <td class="mono">${esc(i.crate_no)}</td>
          <td>${missingChips((i.missing || "").split(",").filter(Boolean))}</td>
          <td>${pending ? '<span class="chip warn">待升正</span>' : '<span class="chip ok">已升正</span>'}</td>
          <td>${esc(i.actor || "—")}<div class="muted mono">${esc(i.created_at || "")}${i.promoted_at ? "<br/>升正 " + esc(i.promoted_at) : ""}</div></td>
          <td>${esc(i.note || "—")}</td>
          <td><button type="button" class="btn-mini" data-act="payload" data-pid="${esc(i.id)}">查看快照</button>
              <pre id="payload-${esc(i.id)}" class="mono payload-box hidden">${esc(payloadPretty)}</pre></td>
          <td class="action-cell">${ops}</td>
        </tr>`;
      }).join("") + `</tbody></table>`;
  }

  function renderArchive(b) {
    const rows = b.archive || [];
    const box = document.getElementById("archive-table");
    if (!rows.length) { box.innerHTML = '<div class="ok-box">归档为空：没有残废记录。</div>'; return; }
    const disabled = canWrite() ? "" : " disabled";
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>木箱</th><th>缺项</th><th>签态</th><th>架态</th><th>冲销票</th><th>凭证</th><th>操作（补正可写）</th>
    </tr></thead><tbody>` +
      rows.map((a) => `<tr class="row-crippled">
        <td class="mono">${esc(a.crate_no)}</td>
        <td>${missingChips(a.missing)}</td>
        <td>${esc(a.seal_status || "—")}</td>
        <td>${esc(a.rack_status || "—")}</td>
        <td class="mono">${esc(a.reversal_no || "无")}</td>
        <td class="mono">${esc(a.release_no || "无")}</td>
        <td class="action-cell">
          ${miniBtn("补正闭环", "repair", `data-id="${esc(a.seal_id)}"`, !canWrite(), "btn-danger")}
          <a class="btn-mini btn-link-like" href="/crates.html">签发页详情</a>
        </td>
      </tr>`).join("") + `</tbody></table>`;
  }

  async function loadAll() {
    const [b, light] = await Promise.all([
      CC.get("/api/credit/review"),
      CC.get("/api/credit/light").catch(() => null)
    ]);
    renderOverview(b);
    renderLight(light);
    renderDiscrepancies(b);
    renderReconcile(b);
    renderReversals(b);
    renderIntents(b);
    renderArchive(b);
  }

  async function postAction(url, okMsg) {
    const res = await CC.postRaw(url, {});
    if (!res.ok) {
      CC.flash((res.data && res.data.error) || ("操作失败 HTTP " + res.status), true);
      if (res.data && res.data.missing) {
        CC.flash(`拒因缺项：${res.data.missing.join("、")}（事务已回滚，正式零增）`, true);
      }
      return false;
    }
    CC.flash(okMsg, false);
    await loadAll();
    return true;
  }

  function bind() {
    CC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => loadAll().catch((e) => CC.flash(e, true));
    document.querySelector(".page-main").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button[data-act]");
      if (!btn || btn.disabled) return;
      const act = btn.dataset.act;
      if (act === "payload") {
        const pre = document.getElementById("payload-" + btn.dataset.pid);
        if (pre) pre.classList.toggle("hidden");
        return;
      }
      if (act === "repair") {
        await postAction(`/api/crates/${btn.dataset.id}/repair`, "残废补正完成：冲销票 + 可出凭证已同事务补齐，窖位恢复可出，归档消项");
        return;
      }
      if (act === "promote") {
        await postAction(`/api/credit/intents/${btn.dataset.iid}/promote`, "乙案意图已升正：三齐同事务补齐，出厂灯转绿");
        return;
      }
    });
  }

  async function start() {
    bind();
    await CC.boot(title);
    await loadAll();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => start().catch((e) => CC.flash(e, true)));
  else start().catch((e) => CC.flash(e, true));
})();
