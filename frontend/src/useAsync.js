import { useCallback, useEffect, useRef, useState } from 'react';

// Loads data on mount and exposes reload() so pages can refresh after a mutation.
export function useAsync(loader, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  const latest = useRef(0);

  const currentLoader = useRef(loader);
  const reload = useCallback(async () => {
    const id = ++latest.current;
    try {
      setError('');
      const result = await currentLoader.current();
      if (id === latest.current) setData(result);
    } catch (e) {
      if (id !== latest.current) return;
      setError(e.message === 'Failed to fetch' ? 'Backend unavailable — start the API and PostgreSQL' : e.message);
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    currentLoader.current = loader;
    reload();
    return () => { latest.current += 1; };
    // The caller supplies the values that change the query.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, error, loading, reload, setError };
}
