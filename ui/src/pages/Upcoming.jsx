import { post } from "../api.js";
import { useAction, useLoad } from "../hooks.js";

export default function Upcoming() {
  const { data, error, reload } = useLoad("/meetings", 15000);
  const act = useAction(reload);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <>
      <h1>Upcoming meetings</h1>
      {act.error && <p className="error">{act.error}</p>}
      {data.length === 0 && <p className="muted">Nothing scheduled. Invite Saras's account to a meeting with a Google Meet link.</p>}
      {data.map((m) => (
        <div className="card" key={m.id}>
          <div className="row">
            <div className="grow">
              <strong>{m.title}</strong>
              <div className="muted">
                {m.when} · <span className="badge">{m.state}</span>
              </div>
              {m.reason && <div className="muted">{m.reason}</div>}
            </div>
            {m.can_skip && (
              <button className="danger" disabled={act.busy} onClick={() => act.run(() => post(`/meetings/${m.id}/skip`))}>
                Skip
              </button>
            )}
          </div>
          {m.state === "scheduled" && (
            <div className="row">
              <label className="grow">
                <span className="muted">Join as</span>
                <select
                  value={m.join_mode}
                  onChange={(e) => act.run(() => post(`/meetings/${m.id}/options`, { join_mode: e.target.value }))}
                >
                  <option value="signed_in">Saras's account (signed in)</option>
                  <option value="guest">Guest (someone admits it)</option>
                </select>
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={m.notetaker_only}
                  onChange={(e) => act.run(() => post(`/meetings/${m.id}/options`, { notetaker_only: e.target.checked }))}
                />
                Notetaker only (never speaks)
              </label>
            </div>
          )}
        </div>
      ))}
    </>
  );
}
