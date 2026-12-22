import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";

// Load a GET endpoint; `reload()` fetches it again.
export function useLoad(path, every = 0) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try {
      setData(await api(path));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, [path]);
  useEffect(() => {
    reload();
    if (!every) return undefined;
    const t = setInterval(reload, every);
    return () => clearInterval(t);
  }, [reload, every]);
  return { data, error, reload };
}

// Run an action, show its error, then reload.
export function useAction(after) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    setError("");
    try {
      const result = await fn();
      if (after) await after();
      return result;
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
    return undefined;
  };
  return { run, error, busy };
}
