import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Users, Gamepad2, Image as ImageIcon } from 'lucide-react';
import { api } from '../lib/api';
import { Button } from '../components/ui/button';
import { Card } from '../components/ui/card';

interface Course {
  id: number;
  name: string;
  semester: string;
  role: string;
}

export default function CoursesPage() {
  const [courses, setCourses] = useState<Course[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const navigate = useNavigate();

  useEffect(() => {
    api
      .get<Course[]>('/game/my-courses')
      .then(setCourses)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load courses'))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="p-8 max-w-4xl">
      <div className="mb-6">
        <h2 className="text-2xl font-bold text-fg">My Courses</h2>
        <p className="text-fg-muted text-sm mt-1">
          Courses you have HOST access to. Course creation and access grants are managed by an
          admin.
        </p>
      </div>

      {error && <p className="text-danger-text mb-4 text-sm">{error}</p>}

      {loading ? (
        <p className="text-fg-muted">Loading…</p>
      ) : courses.length === 0 ? (
        <p className="text-fg-muted">
          No courses yet. Ask an admin to grant you HOST access to a course.
        </p>
      ) : (
        <div className="space-y-3">
          {courses.map((c) => (
            <Card key={c.id} className="flex items-center justify-between px-6 py-4">
              <div>
                <p className="font-semibold text-fg">{c.name}</p>
                <p className="text-fg-muted text-sm">{c.semester}</p>
              </div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => navigate(`/courses/${c.id}/roster`)}>
                  <Users size={14} className="mr-1" /> Roster
                </Button>
                <Button variant="outline" size="sm" onClick={() => navigate(`/courses/${c.id}/images`)}>
                  <ImageIcon size={14} className="mr-1" /> Images
                </Button>
                <Button size="sm" onClick={() => navigate(`/courses/${c.id}/games`)}>
                  <Gamepad2 size={14} className="mr-1" /> Games
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
