// The Host app is served beside Admin (nginx: /admin/ and /host/), so a link to it is a plain
// full-page link, not a router link. It only works when both apps share an origin and both read
// the JWT from the same localStorage key ('token'); on separate vite dev ports it will ask for a
// login instead.
const HOST_APP_BASE = '/host/';

export function hostAppHref(path = 'home'): string {
  return HOST_APP_BASE + path.replace(/^\/+/, '');
}

export function hostCourseGamesHref(courseId: number): string {
  return hostAppHref(`courses/${courseId}/games`);
}
