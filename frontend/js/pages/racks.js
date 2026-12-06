/* 奶酪成熟窖 · 上架入窖（含作废回冲「可出集合」面板） */
(function () {
  const api = "/api/racks";
  const title = "上架入窖";

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function loadAvailable() {
    const box = document.getElementById("available-table");
    if (!box) return;
    const rows = await CC.get("/api/racks/available");
    if (!rows || !rows.length) {
      box.innerHTML = '<p class="muted">可出集合为空：当前没有任何窖位因出厂作废回冲而恢复「可出」（仍锁扣的窖位不计入）。</p>';
    } else {
      box.innerHTML = `<table class="credit-table"><thead><tr>
        <th>窖位 rack_no</th><th>盐渍单 brine_no</th><th>层位 shelf</th><th>状态</th><th>备注</th><th>操作人</th><th>更新时间</th>
      </tr></thead><tbody>` +
        rows.map((r) => `<tr>
          <td class="mono"><strong>${esc(r.rack_no)}</strong></td>
          <td class="mono">${esc(r.brine_no || "—")}</td>
          <td>${esc(r.shelf || "—")}</td>
          <td><span class="chip ok">${esc(r.status)}</span></td>
          <td>${esc(r.note || "—")}</td>
          <td>${esc(r.actor || "—")}</td>
          <td class="mono">${esc(r.updated_at || "")}</td>
        </tr>`).join("") + `</tbody></table>`;
    }
    try {
      const light = await CC.get("/api/credit/light");
      const lb = document.getElementById("rack-light");
      if (lb) {
        const tone = light.tone || (light.ok ? "green" : "red");
        lb.innerHTML = `<div class="light-banner light-${tone}">
          <div class="light-title">${light.ok ? "🟢 出厂灯绿" : "🔴 出厂灯红"} · 可出窖位 ${(light.available_racks || []).length} 个 · 红项 ${(light.red || []).length} 个</div>
          <div class="muted">${esc(light.summary_zh || "")}</div>
        </div>`;
      }
    } catch (_) {}
  }

  async function refresh() {
    const rows = await CC.get(api);
    CC.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await CC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await loadAvailable().catch((e) => CC.flash("可出集合加载失败：" + (e.message || e), true));
  }
  function bind() {
    CC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CC.flash(e, true));
    const ab = document.getElementById("btn-available-refresh");
    if (ab) ab.onclick = () => loadAvailable().catch((e) => CC.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await CC.post(api, body);
        CC.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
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
  function start() {
    bind();
    setTimeout(async () => {
      try { await CC.boot(title); await refresh(); }
      catch (e) { CC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
