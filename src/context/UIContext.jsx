import { createContext, useCallback, useContext, useMemo, useState } from 'react';

/**
 * UI context: lets any page ask the layout to open the passkey modal.
 * The layout owns the modal element and provides these controls.
 */

const UIContext = createContext({ openAuth: () => {}, closeAuth: () => {} });

export function UIProvider({ value, children }) {
  return <UIContext.Provider value={value}>{children}</UIContext.Provider>;
}

export function useUI() {
  return useContext(UIContext);
}

/** Local state helper shared by MainLayout for the auth modal. */
export function useAuthModalState() {
  const [open, setOpen] = useState(false);
  const openAuth = useCallback(() => setOpen(true), []);
  const closeAuth = useCallback(() => setOpen(false), []);
  return useMemo(() => ({ open, openAuth, closeAuth }), [open, openAuth, closeAuth]);
}
