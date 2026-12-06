/* 奶酪成熟窖 · 鲜奶收罐（含收奶侧「出厂作废冲销集合」面板） */
(function () {
  const api = "/api/milks";
  const title = "鲜奶收罐";

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function loadReversals() {
    const box = document.getElementById("reversal-table");
    if (!box) return;
    const tank = (document.getElementById("rev-tank")?.value || "").trim();
    const url = "/api/milks/reversal-set" + (tank ? "?tank_no=" + encodeURIComponent(tank) : "");
    const rows = await CC.get(url);
    if (!rows || !rows.length) {
      box.innerHTML = '<p class="muted">冲销集合为空：没有正式冲销票。若木箱已被「只熄签」，此处仍为空 —— 作废闭环未立，库存虚扣未冲回。</p>';
      return;
    }
    box.innerHTML = `<table class="credit-table"><thead><tr>
      <th>冲销票号</th><th>木箱/签态</th><th>奶罐/牧场/升数</th><th>窖位/架态</th><th>压榨/凝乳/盐渍</th><th>操作人/时间</th><th>原因</th>
    </tr></thead><tbody>` +
      rows.map((r) => `<tr>
        <td class="mono"><strong>${esc(r.reversal_no)}</strong><div class="muted">${esc(r.reversal_status)}</div></td>
        <td class="mono">${esc(r.crate_no)}<div class="muted">签 ${esc(r.seal_status || "—")} · 熟成 ${esc(r.ripen_no || "—")}</div></td>
        <td class="mono">${esc(r.tank_no || "断链")}<div class="muted">${esc(r.farm || "")} · ${r.liters != null ? esc(r.liters) + "L" : "—"}</div></td>
        <td class="mono">${esc(r.rack_no || "—")}<div class="muted">架 ${esc(r.rack_status || "—")} · ${esc(r.brine_no || "")}</div></td>
        <td class="mono">${esc(r.press_no || "—")} / ${esc(r.curd_no || "—")}</td>
        <td>${esc(r.reversal_actor || "—")}<div class="muted mono">${esc(r.reversal_at || "")}</div></td>
        <td>${esc(r.reason || "—")}</td>
      </tr>`).join("") + `</tbody></table>`;
  }

  async function refresh() {
    const rows = await CC.get(api);
    CC.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await CC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await loadReversals().catch((e) => CC.flash("冲销集合加载失败：" + (e.message || e), true));
  }
  function bind() {
    CC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CC.flash(e, true));
    const rb = document.getElementById("btn-rev-refresh");
    if (rb) rb.onclick = () => loadReversals().catch((e) => CC.flash(e, true));
    const tankInput = document.getElementById("rev-tank");
    if (tankInput) tankInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadReversals().catch((err) => CC.flash(err, true));
    });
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
