/**
 * Pure helpers for same-origin TraitorSim3D viewer discoverability links.
 * Fail closed: only safe session ids produce URLs.
 */

/** Matches TraitorSim3D SESSION_ID: alphanumeric, underscore, hyphen. */
const VIEWER_SESSION_ID = /^[A-Za-z0-9_-]{1,128}$/;

export function isValidViewerSessionId(id: unknown): id is string {
  return typeof id === 'string' && VIEWER_SESSION_ID.test(id);
}

export interface Viewer3dUrlOptions {
  /** When true, appends replay=1 for historical completed-session replay. */
  replay?: boolean;
}

/**
 * Build a same-origin /3d/ viewer URL, or null if the session id is invalid.
 */
export function buildViewer3dUrl(
  sessionId: unknown,
  options: Viewer3dUrlOptions = {},
): string | null {
  if (!isValidViewerSessionId(sessionId)) {
    return null;
  }
  const params = new URLSearchParams();
  params.set('session', sessionId);
  if (options.replay) {
    params.set('replay', '1');
  }
  return `/3d/?${params.toString()}`;
}
