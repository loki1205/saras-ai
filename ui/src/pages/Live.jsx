import { useEffect, useState } from "react";
import { post } from "../api.js";
import { useAction } from "../hooks.js";

function clock(seconds) {
  const m = Math.floor(seconds / 60);
  const s = String(seconds % 60).padStart(2, "0");
  return `${m}:${s}`;
}

export default function Live() {
  const [live, setLive] = useState(null);
  const act = useAction();
  useEffect(() => {
    const source = new EventSource("/api/live/events");
    source.onmessage = (e) => setLive(JSON.parse(e.data));
    return () => source.close();
  }, []);
  const control = (name) => act.run(async () => setLive(await post(`/live/${name}`)));
  if (!live) return <p className="muted">Connecting…</p>;
  if (!live.live) return (<><h1>Live</h1><p className="muted">Saras is not in a meeting right now.</p></>);
  return (
    <>
      <h1>Live: {live.title}</h1>
      <div className="card">
        <div className="row">
          <span className="badge">{live.mode}</span>
          {live.paused && <span className="badge">paused</span>}
          {live.notes_stopped && <span className="badge">notes stopped</span>}
          <span className="muted">{clock(live.elapsed_seconds)} in</span>
        </div>
        {act.error && <p className="error">{act.error}</p>}
        <div className="controls" style={{ marginTop: 12 }}>
          {live.paused ? (
            <button className="primary" disabled={act.busy} onClick={() => control("resume")}>Resume</button>
          ) : (
            <button disabled={act.busy} onClick={() => control("pause")}>Pause</button>
          )}
          <button disabled={act.busy || live.notes_stopped} onClick={() => control("stop-notes")}>Stop notes</button>
          <button className="danger" disabled={act.busy} onClick={() => control("leave")}>Leave</button>
        </div>
      </div>
      <div className="card lines">
        {live.notes_stopped ? <span className="muted">Notes are stopped: nothing is shown or saved.</span>
          : live.paused ? <span className="muted">Paused: nothing is recorded.</span>
          : live.transcript.length === 0 ? <span className="muted">Nothing said yet.</span>
          : live.transcript.map((l, i) => <div key={i}>[{l.at}] {l.speaker}: {l.text}</div>)}
      </div>
    </>
  );
}
