export function frameLoop(draw: (now: number) => void): {
  setFps(fps: number): void;
  stop(): void;
} {
  let fps = 30;
  let last = Number.NEGATIVE_INFINITY;
  let handle: number | null = null;
  let stopped = false;

  const tick = (now: number) => {
    handle = requestAnimationFrame(tick);
    if (now - last >= 1000 / fps - 2) {
      last = now;
      draw(now);
    }
  };

  const start = () => {
    if (handle === null && !stopped) {
      handle = requestAnimationFrame(tick);
    }
  };

  const halt = () => {
    if (handle !== null) {
      cancelAnimationFrame(handle);
      handle = null;
    }
  };

  const onVisibility = () => {
    if (document.visibilityState === "hidden") {
      halt();
    } else {
      start();
    }
  };

  document.addEventListener("visibilitychange", onVisibility);
  if (document.visibilityState !== "hidden") {
    start();
  }

  return {
    setFps(value: number) {
      fps = value;
    },
    stop() {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
      halt();
    },
  };
}
