// R15: zero velocity before anything else. While the joystick is on screen it registers its stop here; whatever
// takes the operator away from Drive (Done, back, a swipe, another tab, another page) calls stopDriving() as its
// first step, before the address or the page changes. The joystick also calls it when it's taken off the screen and
// when the browser hides or leaves the page, so a way out nobody listed here still stops the robot. Behind all of
// it the bridge stops a robot it hasn't heard from for 300 ms, and one whose panel disconnects.
let stop: (() => void) | null = null;

export function registerDrive(fn: () => void): () => void {
  stop = fn;
  return () => { if (stop === fn) stop = null; };
}

/** TELEOP_RELEASE now, if a drive is on screen. The bridge answers it with zero velocity. */
export function stopDriving(): void {
  stop?.();
}
