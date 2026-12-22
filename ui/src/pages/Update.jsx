import { useEffect, useState } from "react";
import { post, put } from "../api.js";
import { useAction, useLoad } from "../hooks.js";

export default function Update() {
  const { data, error, reload } = useLoad("/update");
  const act = useAction(reload);
  const [text, setText] = useState("");
  useEffect(() => { if (data) setText(data.text); }, [data]);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <>
      <h1>The update Saras will give</h1>
      {data.cancelled && <p className="card error">Cancelled: Saras will not give an update in the next meeting.</p>}
      <p className="muted">
        {data.exists
          ? `Prepared ${data.prepared || "by hand"}${data.sources ? ` from ${data.sources}` : ""}${data.edited ? " · edited by you" : ""}.`
          : "No update yet. Saras prepares one an hour before each meeting."}
      </p>
      <textarea value={text} onChange={(e) => setText(e.target.value)} aria-label="Update text" />
      {act.error && <p className="error">{act.error}</p>}
      <div className="row" style={{ marginTop: 8 }}>
        <button className="primary" disabled={act.busy || !text.trim() || text === data.text} onClick={() => act.run(() => put("/update", { text }))}>Save</button>
        <button disabled={act.busy} onClick={() => act.run(() => post("/update/regenerate"))}>Regenerate</button>
        {data.cancelled
          ? <button disabled={act.busy} onClick={() => act.run(() => post("/update/restore"))}>Undo cancel</button>
          : <button className="danger" disabled={act.busy} onClick={() => act.run(() => post("/update/cancel"))}>Cancel the update</button>}
      </div>
    </>
  );
}
