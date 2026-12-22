import { BrowserRouter, Navigate, Outlet, Route, Routes, useNavigate, NavLink } from 'react-router-dom';
import { Home, BookOpen, History, LogOut } from 'lucide-react';
import LoginPage from './pages/LoginPage';
import HomePage from './pages/HomePage';
import CoursesPage from './pages/CoursesPage';
import RosterPage from './pages/RosterPage';
import GamesPage from './pages/GamesPage';
import QuestionEditorPage from './pages/QuestionEditorPage';
import AiAuthoringPage from './pages/AiAuthoringPage';
import SessionsPage from './pages/SessionsPage';
import ImagesPage from './pages/ImagesPage';
import GameLayout from './pages/game/GameLayout';
import LobbyPage from './pages/game/LobbyPage';
import QuestionPage from './pages/game/QuestionPage';
import ResultsPage from './pages/game/ResultsPage';
import GameOverPage from './pages/game/GameOverPage';
import { ThemeToggle } from './components/ThemeToggle';

function RequireAuth() {
  if (!localStorage.getItem('token')) return <Navigate to="/login" replace />;
  return <Outlet />;
}

function HostLayout() {
  const navigate = useNavigate();

  function logout() {
    localStorage.removeItem('token');
    navigate('/login');
  }

  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition-colors ${
      isActive
        ? 'bg-accent text-on-accent'
        : 'text-fg-secondary hover:bg-raised hover:text-fg'
    }`;

  return (
    <div className="flex min-h-screen">
      <aside className="w-56 shrink-0 bg-canvas border-r border-line flex flex-col">
        <div className="px-6 py-5 border-b border-line">
          <h1 className="text-lg font-bold text-fg">Buzzer Host</h1>
        </div>
        <nav className="flex-1 p-3 space-y-1">
          <NavLink to="/home" className={linkClass}>
            <Home size={16} /> Home
          </NavLink>
          <NavLink to="/courses" className={linkClass}>
            <BookOpen size={16} /> Courses
          </NavLink>
          <NavLink to="/sessions" className={linkClass}>
            <History size={16} /> Sessions
          </NavLink>
        </nav>
        <div className="p-3 border-t border-line space-y-1">
          <ThemeToggle variant="inline" />
          <button
            onClick={logout}
            className="flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium text-fg-secondary hover:bg-raised hover:text-fg w-full transition-colors"
          >
            <LogOut size={16} /> Logout
          </button>
        </div>
      </aside>

      <main className="flex-1 overflow-auto">
        <Outlet />
      </main>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<RequireAuth />}>
          <Route element={<HostLayout />}>
            <Route path="/home" element={<HomePage />} />
            <Route path="/courses" element={<CoursesPage />} />
            <Route path="/courses/:courseId/roster" element={<RosterPage />} />
            <Route path="/courses/:courseId/games" element={<GamesPage />} />
            <Route path="/courses/:courseId/games/:gameId/questions" element={<QuestionEditorPage />} />
            <Route path="/courses/:courseId/images" element={<ImagesPage />} />
            <Route path="/games/generate" element={<AiAuthoringPage />} />
            <Route path="/sessions" element={<SessionsPage />} />
          </Route>
          <Route path="/game/:code" element={<GameLayout />}>
            <Route path="lobby" element={<LobbyPage />} />
            <Route path="question" element={<QuestionPage />} />
            <Route path="results" element={<ResultsPage />} />
            <Route path="gameover" element={<GameOverPage />} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
