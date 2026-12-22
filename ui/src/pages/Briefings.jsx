import { useState } from "react";
import { api } from "../api.js";
import { useLoad } from "../hooks.js";

export default function Briefings() {
  const { data, error } = useLoad("/briefings");
  const [open, setOpen] = useState(null);
  const [failed, setFailed] = useState("");
  const show = async (id) => {
    try { setOpen(await api(`/briefings/${id}`)); setFailed(""); } catch (e) { setFailed(e.message); }
  };
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  if (open) {
    return (
      <>
        <p><button onClick={() => setOpen(null)}>← All briefings</button></p>
        <h1>{open.subject}</h1>
        <iframe title="Briefing" sandbox="" srcDoc={open.html} />
        <details className="card"><summary>Full transcript</summary><pre className="lines" style={{ whiteSpace: "pre-wrap" }}>{open.transcript}</pre></details>
      </>
    );
  }
  return (
    <>
      <h1>Briefings, last 30 days</h1>
      {failed && <p className="error">{failed}</p>}
      {data.length === 0 && <p className="muted">No briefings yet.</p>}
      {data.map((b) => (
        <div className="card row" key={b.id}>
          <div className="grow"><strong>{b.subject}</strong><div className="muted">{new Date(b.created_at * 1000).toLocaleString()} · {b.sent ? "emailed" : "not emailed yet"}</div></div>
          <button onClick={() => show(b.id)}>Open</button>
        </div>
      ))}
    </>
  );
}
