import { useEffect, useState } from "react";
import { put } from "../api.js";
import { useAction, useLoad } from "../hooks.js";

export default function Settings() {
  const { data, error, reload } = useLoad("/settings");
  const act = useAction(reload);
  const [form, setForm] = useState(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (data) setForm({ ...data, repos: data.repos.join("\n"), display_names: data.display_names.join("\n") });
  }, [data]);
  if (error) return <p className="error">{error}</p>;
  if (!form) return <p className="muted">Loading…</p>;
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const lines = (s) => s.split("\n").map((x) => x.trim()).filter(Boolean);
  const save = () => act.run(async () => {
    await put("/settings", {
      repos: lines(form.repos), display_names: lines(form.display_names), max_chime_ins: Number(form.max_chime_ins),
      gpu_monthly_limit_usd: Number(form.gpu_monthly_limit_usd), gemini_cost_cap_usd: Number(form.gemini_cost_cap_usd),
      keep_meetings: form.keep_meetings, eval_capture: form.eval_capture,
    });
    setSaved(true);
  });
  return (
    <>
      <h1>Settings</h1>
      <div className="card">
        <label>GitHub repos Saras may read (one per line, owner/name)<textarea style={{ minHeight: 90 }} value={form.repos} onChange={set("repos")} /></label>
        <label>Names you appear as in meetings (one per line)<textarea style={{ minHeight: 90 }} value={form.display_names} onChange={set("display_names")} /></label>
        <label>Chime-ins per meeting<input type="number" min="0" max="20" value={form.max_chime_ins} onChange={set("max_chime_ins")} /></label>
        <label>GPU budget per month (USD)<input type="number" min="0" step="0.5" value={form.gpu_monthly_limit_usd} onChange={set("gpu_monthly_limit_usd")} /></label>
        <label>Gemini cap per meeting (USD)<input type="number" min="0" step="0.05" value={form.gemini_cost_cap_usd} onChange={set("gemini_cost_cap_usd")} /></label>
        <label className="check"><input type="checkbox" checked={form.keep_meetings} onChange={set("keep_meetings")} />Keep transcripts and records after the briefing is sent</label>
        <label className="check"><input type="checkbox" checked={!!form.eval_capture} onChange={set("eval_capture")} />Allow `saras eval capture` to turn a kept meeting into a test scenario (names are replaced)</label>
        {act.error && <p className="error">{act.error}</p>}
        <button className="primary" disabled={act.busy} onClick={save}>Save</button>
        {saved && !act.error && <p className="muted">Saved to saras.toml. Restart `saras daemon` for it to take effect.</p>}
      </div>
    </>
  );
}
