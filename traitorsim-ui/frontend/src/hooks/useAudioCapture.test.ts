import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useAudioCapture } from './useAudioCapture';

interface FakeTrack {
  label: string;
  stop: ReturnType<typeof vi.fn>;
}

interface FakeMediaStream {
  getTracks: () => FakeTrack[];
  getAudioTracks: () => FakeTrack[];
}

interface FakeProcessorNode {
  onaudioprocess: ((event: AudioProcessingEvent) => void) | null;
  connect: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
}

interface FakeAudioNode {
  connect: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
}

interface FakeAnalyserNode extends FakeAudioNode {
  fftSize: number;
  smoothingTimeConstant: number;
  frequencyBinCount: number;
  getByteFrequencyData: ReturnType<typeof vi.fn>;
}

interface FakeAudioContextInstance {
  state: AudioContextState;
  destination: Record<string, never>;
  close: ReturnType<typeof vi.fn>;
  createMediaStreamSource: ReturnType<typeof vi.fn>;
  createAnalyser: ReturnType<typeof vi.fn>;
  createScriptProcessor: ReturnType<typeof vi.fn>;
}

describe('useAudioCapture cleanup & unmount leak prevention', () => {
  const originalAudioContext = globalThis.AudioContext;
  const originalMediaDevices = navigator.mediaDevices;
  const originalRAF = globalThis.requestAnimationFrame;
  const originalCancelRAF = globalThis.cancelAnimationFrame;

  let audioContextSpy: ReturnType<typeof vi.fn>;
  let createdProcessor: FakeProcessorNode | null;
  let createdContext: FakeAudioContextInstance | null;

  beforeEach(() => {
    createdProcessor = null;
    createdContext = null;

    audioContextSpy = vi.fn().mockImplementation(() => {
      const sourceNode: FakeAudioNode = {
        connect: vi.fn(),
        disconnect: vi.fn(),
      };
      const analyserNode: FakeAnalyserNode = {
        fftSize: 0,
        smoothingTimeConstant: 0,
        frequencyBinCount: 128,
        getByteFrequencyData: vi.fn(),
        connect: vi.fn(),
        disconnect: vi.fn(),
      };
      const processorNode: FakeProcessorNode = {
        onaudioprocess: null,
        connect: vi.fn(),
        disconnect: vi.fn(),
      };
      createdProcessor = processorNode;

      const ctx: FakeAudioContextInstance = {
        state: 'running',
        destination: {},
        close: vi.fn().mockImplementation(() => {
          ctx.state = 'closed';
          return Promise.resolve();
        }),
        createMediaStreamSource: vi.fn().mockReturnValue(sourceNode),
        createAnalyser: vi.fn().mockReturnValue(analyserNode),
        createScriptProcessor: vi.fn().mockReturnValue(processorNode),
      };
      createdContext = ctx;
      return ctx;
    });

    Object.defineProperty(globalThis, 'AudioContext', {
      writable: true,
      configurable: true,
      value: audioContextSpy,
    });
    Object.defineProperty(globalThis, 'requestAnimationFrame', {
      writable: true,
      configurable: true,
      value: vi.fn().mockReturnValue(1),
    });
    Object.defineProperty(globalThis, 'cancelAnimationFrame', {
      writable: true,
      configurable: true,
      value: vi.fn(),
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'AudioContext', {
      writable: true,
      configurable: true,
      value: originalAudioContext,
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      writable: true,
      configurable: true,
      value: originalMediaDevices,
    });
    Object.defineProperty(globalThis, 'requestAnimationFrame', {
      writable: true,
      configurable: true,
      value: originalRAF,
    });
    Object.defineProperty(globalThis, 'cancelAnimationFrame', {
      writable: true,
      configurable: true,
      value: originalCancelRAF,
    });
    vi.restoreAllMocks();
  });

  it('stops MediaStream tracks and skips AudioContext if unmounted while getUserMedia is pending', async () => {
    let resolveStream!: (stream: FakeMediaStream) => void;
    const pendingPromise = new Promise<FakeMediaStream>((resolve) => {
      resolveStream = resolve;
    });

    Object.defineProperty(navigator, 'mediaDevices', {
      writable: true,
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockReturnValue(pendingPromise),
      },
    });

    const track: FakeTrack = { label: 'Built-in Mic', stop: vi.fn() };
    const fakeStream: FakeMediaStream = {
      getTracks: () => [track],
      getAudioTracks: () => [track],
    };

    const { result, unmount } = renderHook(() => useAudioCapture());

    let startPromise!: Promise<void>;
    act(() => {
      startPromise = result.current[1].startCapture();
    });

    // Unmount BEFORE getUserMedia resolves
    unmount();

    await act(async () => {
      resolveStream(fakeStream);
      await startPromise;
    });

    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(audioContextSpy).not.toHaveBeenCalled();
  });

  it('disconnects ScriptProcessorNode, clears onaudioprocess, closes AudioContext, and stops tracks on cleanup', async () => {
    const track: FakeTrack = { label: 'USB Mic', stop: vi.fn() };
    const fakeStream: FakeMediaStream = {
      getTracks: () => [track],
      getAudioTracks: () => [track],
    };

    Object.defineProperty(navigator, 'mediaDevices', {
      writable: true,
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockResolvedValue(fakeStream),
      },
    });

    const { result, unmount } = renderHook(() => useAudioCapture());

    await act(async () => {
      await result.current[1].startCapture();
    });

    expect(result.current[0].isCapturing).toBe(true);
    expect(createdProcessor).not.toBeNull();
    expect(createdProcessor?.onaudioprocess).not.toBeNull();

    act(() => {
      result.current[1].stopCapture();
    });

    expect(createdProcessor?.onaudioprocess).toBeNull();
    expect(createdProcessor?.disconnect).toHaveBeenCalledTimes(1);
    expect(createdContext?.close).toHaveBeenCalledTimes(1);
    expect(track.stop).toHaveBeenCalledTimes(1);

    unmount();
  });
});
