import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';

/**
 * Session context: tracks the signed-in passkey user.
 *
 * The server only ever exposes an 8-character short form of the Blind_UID;
 * nothing sensitive is stored in browser state.
 */

const SessionContext = createContext(null);

const IDLE = { status: 'idle', user: null, error: null };

export function SessionProvider({ children }) {
  const [state, setState] = useState({ status: 'loading', user: null, error: null });

  const refresh = useCallback(async () => {
    try {
      const data = await api.get('/api/session');
      setState({
        status: 'ready',
        user: data && data.authenticated ? data : null,
        error: null,
      });
      return data;
    } catch (err) {
      setState({ status: 'ready', user: null, error: err.message || 'error' });
      return null;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.post('/api/logout');
    } catch {
      // Even if the call fails locally, drop client-side session state.
    }
    setState((prev) => ({ ...IDLE, status: 'ready', error: prev.error }));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const value = useMemo(
    () => ({
      status: state.status,
      user: state.user,
      error: state.error,
      isAuthenticated: !!state.user,
      refresh,
      logout,
    }),
    [state, refresh, logout],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error('useSession must be used inside <SessionProvider>');
  return ctx;
}
