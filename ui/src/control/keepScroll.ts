import { type RefObject, useLayoutEffect } from "react";

/** B13, B14: a scrolled panel stays where the operator left it while its content refreshes. When a line goes, the
 *  browser clamps the scroll to the shorter content, and when the line comes back it doesn't undo that; this does.
 *  At the end, it stays at the end. Only a clamp is undone: any other scroll is the operator's, and is kept. */
export function useKeepScroll(box: RefObject<HTMLElement | null>, on: unknown) {
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const max = () => el.scrollHeight - el.clientHeight;
    let want = el.scrollTop, atEnd = false, was = max();
    const onScroll = () => {
      const now = max();
      if (now < was - 1 && el.scrollTop >= now - 1 && want > now) return; // the clamp: the content got shorter
      want = el.scrollTop;
      atEnd = want > 0 && want >= now - 2;
      was = now;
    };
    const sizes = new ResizeObserver(() => {
      const now = max();
      if (now === was) return;
      was = now;
      const to = atEnd ? now : Math.min(want, now);
      if (Math.abs(el.scrollTop - to) > 1) el.scrollTop = to;
    });
    const watch = () => { sizes.disconnect(); sizes.observe(el); for (const c of el.children) sizes.observe(c); };
    const blocks = new MutationObserver(watch);
    watch();
    blocks.observe(el, { childList: true });
    const onTap = () => { atEnd = false; }; // opening More details at the end shows its start, not its end
    el.addEventListener("scroll", onScroll, { passive: true });
    el.addEventListener("click", onTap, true);
    return () => { el.removeEventListener("scroll", onScroll); el.removeEventListener("click", onTap, true); sizes.disconnect(); blocks.disconnect(); };
  }, [box, on]);
}
