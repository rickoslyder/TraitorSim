/**
 * Pure URL/ID helper for same-origin TraitorSim3D viewer links.
 */
import { describe, it, expect } from 'vitest';
import { buildViewer3dUrl, isValidViewerSessionId } from './viewer3d';

describe('isValidViewerSessionId', () => {
  it('accepts alphanumeric ids with underscore and hyphen', () => {
    expect(isValidViewerSessionId('game_20260104_012251')).toBe(true);
    expect(isValidViewerSessionId('safe-session')).toBe(true);
    expect(isValidViewerSessionId('A1')).toBe(true);
  });

  it('rejects empty, non-string, and unsafe ids', () => {
    expect(isValidViewerSessionId('')).toBe(false);
    expect(isValidViewerSessionId('   ')).toBe(false);
    expect(isValidViewerSessionId(null)).toBe(false);
    expect(isValidViewerSessionId(undefined)).toBe(false);
    expect(isValidViewerSessionId(42)).toBe(false);
    expect(isValidViewerSessionId('../etc')).toBe(false);
    expect(isValidViewerSessionId('a b')).toBe(false);
    expect(isValidViewerSessionId('a/b')).toBe(false);
    expect(isValidViewerSessionId('a?b')).toBe(false);
    expect(isValidViewerSessionId('a&b')).toBe(false);
    expect(isValidViewerSessionId('a'.repeat(129))).toBe(false);
  });
});

describe('buildViewer3dUrl', () => {
  it('builds live same-origin URL with encoded session', () => {
    expect(buildViewer3dUrl('game_20260104_012251')).toBe(
      '/3d/?session=game_20260104_012251',
    );
  });

  it('builds replay URL with replay=1', () => {
    expect(buildViewer3dUrl('game_20260104_012251', { replay: true })).toBe(
      '/3d/?session=game_20260104_012251&replay=1',
    );
  });

  it('encodes session ids that need percent-encoding while remaining valid', () => {
    // underscore/hyphen only — still uses encodeURIComponent path
    const id = 'game_safe-01';
    expect(buildViewer3dUrl(id)).toBe(`/3d/?session=${encodeURIComponent(id)}`);
  });

  it('returns null for invalid ids (fail closed)', () => {
    expect(buildViewer3dUrl('')).toBeNull();
    expect(buildViewer3dUrl('../x')).toBeNull();
    expect(buildViewer3dUrl('a b')).toBeNull();
  });
});
