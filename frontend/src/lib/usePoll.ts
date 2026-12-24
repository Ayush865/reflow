import { useCallback, useEffect, useRef, useState } from "react";

interface State<T> {
  key: string;
  data?: T;
  error?: Error;
}

/**
 * Loads `key`, then reloads for as long as `interval` returns a delay. A failed load is retried
 * only while earlier data exists, so a page that was live stays live through an API restart.
 */
export function usePoll<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
  interval?: (data: T) => number | null,
) {
  const [state, setState] = useState<State<T>>({ key: key ?? "" });
  const [tick, setTick] = useState(0);
  const latest = useRef({ load, interval });
  useEffect(() => {
    latest.current = { load, interval };
  });

  useEffect(() => {
    if (key === null) return;
    const abort = new AbortController();
    let timer: number | undefined;
    let last: T | undefined;
    const run = async () => {
      try {
        const data = await latest.current.load(abort.signal);
        if (abort.signal.aborted) return;
        last = data;
        setState({ key, data });
        const delay = latest.current.interval?.(data);
        if (delay != null) timer = window.setTimeout(run, delay);
      } catch (error) {
        if (abort.signal.aborted) return;
        setState((s) => ({ key, data: s.key === key ? s.data : undefined, error: error as Error }));
        if (last !== undefined) timer = window.setTimeout(run, 5000);
      }
    };
    void run();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [key, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const current = key !== null && state.key === key;
  const data = current ? state.data : undefined;
  const error = current ? state.error : undefined;
  return { data, error, loading: key !== null && data === undefined && error === undefined, reload };
}
