import { NavLink, Link, Outlet } from 'react-router-dom';
import { useSession } from '../context/SessionContext';
import { UIProvider } from '../context/UIContext';
import { useTheme } from '../hooks/useTheme';
import { AuthModal } from '../components/AuthModal';
import { useAuthModalState } from '../context/UIContext';

/**
 * Application shell: sticky header with wordmark, nav, theme toggle,
 * session chip and auth modal; footer with the privacy notice.
 */

export function MainLayout() {
  const { isAuthenticated, user, logout } = useSession();
  const { theme, toggleTheme } = useTheme();
  const authModal = useAuthModalState();

  return (
    <UIProvider value={authModal}>
      <div className="app-shell">
        <a className="skip-link" href="#main">
          Skip to content
        </a>

        <header className="site-header">
          <div className="container">
            <Link to="/" className="wordmark" aria-label="Veritas Wall home">
              <span className="mark" aria-hidden="true" />
              Veritas Wall
            </Link>

            <nav className="nav-links" aria-label="Main">
              <NavLink to="/" end>
                Feed
              </NavLink>
              <NavLink to="/compose">Write</NavLink>
              {isAuthenticated ? (
                <>
                  <span className="session-chip" title="Your anonymous pseudonym (first 8 characters)">
                    #{user.blind_uid_short}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={logout}
                  >
                    Sign out
                  </button>
                </>
              ) : (
                <button type="button" className="btn btn-sm btn-primary" onClick={authModal.openAuth}>
                  Sign in
                </button>
              )}
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={toggleTheme}
                aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
              >
                {theme === 'dark' ? '☀️' : '🌙'}
              </button>
            </nav>
          </div>
        </header>

        <main id="main" className="container">
          <Outlet />
        </main>

        <footer className="site-footer">
          <div className="container">
            <p>
              <strong>Veritas Wall</strong> — anonymous post-mortems from a
              verified university community.
            </p>
            <p>
              Posts are separated from accounts: the server stores a pseudonym
              derived from your passkey, and public APIs never reveal it beyond
              8 characters of your own. Login events and IP addresses are
              logged for security and purged after 30 days — separately from
              content.
            </p>
            <p className="faint">
              Pseudonymity is not full anonymity: timing, network and language
              patterns can still correlate posts. Read the privacy notice before
              posting sensitive material.
            </p>
          </div>
        </footer>

        <AuthModal open={authModal.open} onClose={authModal.closeAuth} />
      </div>
    </UIProvider>
  );
}
