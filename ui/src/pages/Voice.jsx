import { useRef, useState } from "react";
import { api, encodeWav, post } from "../api.js";
import { useLoad } from "../hooks.js";

export default function Voice() {
  const { data } = useLoad("/voice/script");
  const [blob, setBlob] = useState(null);
  const [recording, setRecording] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const rec = useRef(null);

  const say = (ok, text) => { setError(ok ? "" : text); setMessage(ok ? text : ""); };
  const send = async (path, body, type) => {
    const res = await fetch(`/api${path}`, { method: "POST", headers: { "content-type": type }, body });
    const json = await res.json();
    if (!res.ok) throw new Error(json.detail || "Failed");
    return json;
  };
  const guard = async (fn) => { setBusy(true); try { await fn(); } catch (e) { say(false, e.message); } finally { setBusy(false); } };

  async function start() {
    setBlob(null); setMessage(""); setError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false } });
      const ctx = new AudioContext();
      const source = ctx.createMediaStreamSource(stream);
      const node = ctx.createScriptProcessor(4096, 1, 1);
      const chunks = [];
      node.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
      source.connect(node);
      node.connect(ctx.destination);
      rec.current = { stream, ctx, node, source, chunks };
      setRecording(true);
    } catch {
      say(false, "The microphone is not available. Allow it for this page, or upload a recording instead.");
    }
  }
  function stop() {
    const { stream, ctx, node, source, chunks } = rec.current;
    node.disconnect(); source.disconnect(); stream.getTracks().forEach((t) => t.stop());
    const all = new Float32Array(chunks.reduce((n, c) => n + c.length, 0));
    let o = 0; chunks.forEach((c) => { all.set(c, o); o += c.length; });
    setBlob(encodeWav(all, ctx.sampleRate));
    ctx.close();
    setRecording(false);
  }
  const check = () => guard(async () => {
    const r = await send("/voice/check", blob, blob.type || "audio/wav");
    say(true, `Good sample: ${r.seconds}s, ${r.rms_dbfs} dBFS. Save it to use it.`);
  });
  const save = () => guard(async () => {
    const r = await send("/voice", blob, blob.type || "audio/wav");
    say(true, `Saved (${r.seconds}s). Saras will use this voice from the next meeting.`);
  });
  const hear = () => guard(async () => {
    const res = await post("/voice/hear", {});
    const audio = new Audio(URL.createObjectURL(await res.blob()));
    await audio.play();
    say(true, "Playing the test sentence.");
  });

  return (
    <>
      <h1>Your voice</h1>
      <div className="card">
        <p className="muted">Read this aloud, 10 to 30 seconds, close to the microphone, in a quiet room:</p>
        <p>{data?.script}</p>
        <div className="row">
          {recording
            ? <button className="danger" onClick={stop}>Stop recording</button>
            : <button className="primary" disabled={busy} onClick={start}>Record</button>}
          <label className="grow">
            <span className="muted">or upload a WAV or MP3</span>
            <input type="file" accept="audio/*" onChange={(e) => e.target.files[0] && setBlob(e.target.files[0])} />
          </label>
        </div>
        {blob && !recording && (
          <>
            <audio controls src={URL.createObjectURL(blob)} style={{ width: "100%", marginTop: 8 }} />
            <div className="row" style={{ marginTop: 8 }}>
              <button disabled={busy} onClick={check}>Check quality</button>
              <button className="primary" disabled={busy} onClick={save}>Save as my voice</button>
            </div>
          </>
        )}
        {message && <p>{message}</p>}
        {error && <p className="error">{error}</p>}
      </div>
      <div className="card">
        <p className="muted">Hear what Saras sounds like with the saved voice (starts the speech GPU if it is off).</p>
        <button disabled={busy} onClick={hear}>Hear it</button>
      </div>
    </>
  );
}
