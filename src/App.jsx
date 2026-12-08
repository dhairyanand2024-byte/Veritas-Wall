import { Routes, Route } from 'react-router-dom';
import { MainLayout } from './layouts/MainLayout';
import { FeedPage } from './pages/FeedPage';
import { PostDetailPage } from './pages/PostDetailPage';
import { ComposePage } from './pages/ComposePage';
import { EmptyState } from './components/states';

/**
 * Route table. All pages render inside the MainLayout shell.
 * The 404 route keeps the shell (nav/footer) for orientation.
 */

function NotFoundPage() {
  return (
    <EmptyState title="Page not found.">
      The page you requested does not exist.
    </EmptyState>
  );
}

export default function App() {
  return (
    <Routes>
      <Route element={<MainLayout />}>
        <Route index element={<FeedPage />} />
        <Route path="/posts/:postId" element={<PostDetailPage />} />
        <Route path="/compose" element={<ComposePage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
