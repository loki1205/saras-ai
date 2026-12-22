import { useState } from "react";
import { post } from "../api.js";
import { useAction, useLoad } from "../hooks.js";

export default function Notes() {
  const { data, error, reload } = useLoad("/notes");
  const act = useAction(reload);
  const [text, setText] = useState("");
  const add = (blocker) => act.run(async () => { await post("/notes", { text, blocker }); setText(""); });
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  const days = {};
  data.forEach((n) => { (days[n.created.slice(0, 10)] ||= []).push(n); });
  const active = data.filter((n) => n.active_blocker).length;
  return (
    <>
      <h1>Notes</h1>
      <div className="card">
        <input type="text" value={text} onChange={(e) => setText(e.target.value)} placeholder="A note or wish for your meetings" aria-label="Note" />
        {act.error && <p className="error">{act.error}</p>}
        <div className="row" style={{ marginTop: 8 }}>
          <button className="primary" disabled={act.busy || !text.trim()} onClick={() => add(false)}>Add note</button>
          <button disabled={act.busy || !text.trim()} onClick={() => add(true)}>Add blocker</button>
          <button disabled={act.busy || !active} onClick={() => act.run(() => post("/blockers/clear"))}>Clear all blockers ({active})</button>
        </div>
      </div>
      {Object.entries(days).map(([day, notes]) => (
        <div className="card" key={day}>
          <strong>{day}</strong>
          {notes.map((n) => (
            <div className="row" key={n.id}>
              <div className="grow">
                {n.blocker && <span className="badge">{n.cleared ? "blocker, cleared" : "blocker"}</span>} {n.text}
              </div>
              {n.active_blocker && <button disabled={act.busy} onClick={() => act.run(() => post(`/notes/${n.id}/clear`))}>Clear</button>}
            </div>
          ))}
        </div>
      ))}
    </>
  );
}
