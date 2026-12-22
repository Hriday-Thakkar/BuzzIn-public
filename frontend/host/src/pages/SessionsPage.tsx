import { useEffect, useState } from 'react';
import { Download, FileText, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { Button } from '../components/ui/button';
import { Card } from '../components/ui/card';

// Note: this is the leaner ActiveSessionItem shape from GET /game/my-sessions
// (session_id, room_code, status, game_title, course_name, course_semester),
// not Admin's richer cross-host AdminSessionItem -- there is no game_id,
// course_id, host_display_name, created_at, completed_at or player_count
// here. See docs/plans/host-admin-restructure.md.
interface SessionItem {
  session_id: string;
  room_code: string;
  status: string;
  game_title: string;
  course_name: string;
  course_semester: string;
}

type StatusFilter = 'ALL' | 'LOBBY' | 'IN_PROGRESS' | 'COMPLETED' | 'ABANDONED';

const STATUS_COLORS: Record<string, string> = {
  LOBBY: 'bg-raised text-fg-secondary',
  IN_PROGRESS: 'bg-success-soft text-success-text',
  COMPLETED: 'bg-accent-soft text-accent-text',
  ABANDONED: 'bg-danger-soft text-danger-text',
};

function statusLabel(s: string) {
  if (s === 'IN_PROGRESS') return 'In Progress';
  return s.charAt(0) + s.slice(1).toLowerCase();
}

export default function SessionsPage() {
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('ALL');
  const [downloading, setDownloading] = useState<string | null>(null);
  const [reportLoading, setReportLoading] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  async function load() {
    setLoading(true);
    setError('');
    try {
      const data = await api.get<SessionItem[]>('/game/my-sessions');
      setSessions(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load sessions');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, []);

  async function handleExport(sessionId: string) {
    setDownloading(sessionId);
    setError('');
    try {
      // Host-facing export is raw CSV only, no options -- the canvas-format
      // export with roster-matching/per-question toggles stays admin-only.
      await api.download(`/game/sessions/${sessionId}/export`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Export failed');
    } finally {
      setDownloading(null);
    }
  }

  async function handleReport(sessionId: string) {
    setReportLoading(sessionId);
    setError('');
    try {
      await api.download(`/game/sessions/${sessionId}/report`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Report download failed');
    } finally {
      setReportLoading(null);
    }
  }

  async function handleDelete(sessionId: string) {
    try {
      await api.delete(`/game/sessions/${sessionId}`);
      setSessions((prev) => prev.filter((s) => s.session_id !== sessionId));
      setConfirmDelete(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed');
    }
  }

  const filters: StatusFilter[] = ['ALL', 'IN_PROGRESS', 'COMPLETED', 'LOBBY', 'ABANDONED'];
  const visible = statusFilter === 'ALL' ? sessions : sessions.filter((s) => s.status === statusFilter);

  return (
    <div className="p-8 max-w-4xl">
      <div className="flex items-center justify-between mb-6">
        <h2 className="text-2xl font-bold text-fg">My Sessions</h2>
        <div className="flex gap-1 bg-surface rounded-lg p-1">
          {filters.map((f) => (
            <button
              key={f}
              onClick={() => setStatusFilter(f)}
              className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
                statusFilter === f
                  ? 'bg-accent text-on-accent'
                  : 'text-fg-muted hover:text-fg'
              }`}
            >
              {f === 'ALL' ? 'All' : f === 'IN_PROGRESS' ? 'In Progress' : statusLabel(f)}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="text-danger-text mb-4 text-sm">{error}</p>}

      {loading ? (
        <p className="text-fg-muted">Loading…</p>
      ) : visible.length === 0 ? (
        <p className="text-fg-muted">No sessions found.</p>
      ) : (
        <div className="space-y-2">
          {visible.map((s) => {
            const isDeleting = confirmDelete === s.session_id;

            return (
              <Card key={s.session_id} className="flex items-center gap-4 px-5 py-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-fg">{s.game_title}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${STATUS_COLORS[s.status] ?? 'bg-raised text-fg-secondary'}`}>
                      {statusLabel(s.status)}
                    </span>
                  </div>
                  <p className="text-fg-muted text-sm mt-0.5">
                    {s.course_name} · {s.course_semester}
                  </p>
                  <p className="text-fg-muted text-xs mt-0.5">
                    Room <span className="font-mono text-fg-muted">{s.room_code}</span>
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={reportLoading === s.session_id}
                    onClick={() => void handleReport(s.session_id)}
                    title="Download standalone HTML report"
                  >
                    <FileText size={13} className="mr-1" />
                    {reportLoading === s.session_id ? 'Building…' : 'Report'}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={downloading === s.session_id}
                    onClick={() => void handleExport(s.session_id)}
                    title="Download per-player CSV scores"
                  >
                    <Download size={13} className="mr-1" />
                    {downloading === s.session_id ? 'Downloading…' : 'Scores CSV'}
                  </Button>
                  {isDeleting ? (
                    <>
                      <span className="text-danger-text text-xs">Delete all data?</span>
                      <Button size="sm" variant="destructive" onClick={() => void handleDelete(s.session_id)}>
                        Confirm
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(null)}>
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <Button size="sm" variant="destructive" onClick={() => setConfirmDelete(s.session_id)}>
                      <Trash2 size={13} />
                    </Button>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
