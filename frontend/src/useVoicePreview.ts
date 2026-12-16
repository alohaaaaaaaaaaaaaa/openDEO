import { useEffect, useRef, useState } from "react";

type Playing = {
  audio: HTMLAudioElement;
  gain?: GainNode;
};

function release(current: Playing | null) {
  if (!current) return;
  current.audio.onended = current.audio.onerror = null;
  current.audio.pause();
  current.gain?.disconnect();
}

export function useVoicePreview(saving: boolean) {
  const context = useRef<AudioContext | null>(null);
  const active = useRef<Playing | null>(null);
  const [playing, setPlaying] = useState("");
  const [error, setError] = useState(false);

  function stop() {
    release(active.current);
    active.current = null;
    setPlaying("");
    setError(false);
  }

  useEffect(() => {
    if (saving) stop();
  }, [saving]);

  useEffect(
    () => () => {
      release(active.current);
      active.current = null;
      void context.current?.close();
      context.current = null;
    },
    [],
  );

  function toggle(clip: string, gainDb: number) {
    stop();
    if (playing === clip) return;
    const audio = new Audio(`/assets/voice-${clip}.mp3`);
    const current: Playing = { audio };
    active.current = current;
    setPlaying(clip);
    function finish(failed: boolean) {
      // A previous play() can reject after another voice has started.
      if (active.current !== current) return;
      stop();
      setError(failed);
    }
    audio.onended = () => finish(false);
    audio.onerror = () => finish(true);

    document
      .querySelectorAll<HTMLMediaElement>("video, audio")
      .forEach((media) => {
        if (!media.paused) media.pause();
      });
    try {
      if (window.AudioContext) {
        const ctx = (context.current ??= new AudioContext());
        const gain = ctx.createGain();
        gain.gain.value = 10 ** (gainDb / 20);
        ctx
          .createMediaElementSource(audio)
          .connect(gain)
          .connect(ctx.destination);
        current.gain = gain;
        if (ctx.state === "suspended")
          void ctx.resume().catch(() => finish(true));
      }
      void audio.play().catch(() => finish(true));
    } catch {
      finish(true);
    }
  }
  return { playing, error, toggle, stop };
}
