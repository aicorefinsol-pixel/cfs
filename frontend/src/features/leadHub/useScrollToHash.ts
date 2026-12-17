import { useEffect } from "react";
import { useLocation } from "react-router-dom";

/** After the page has its data, bring the form named by the URL hash into view and focus it (a plain browser hash
 * cannot do this: the form does not exist until the lead has loaded). */
export function useScrollToHash(ready: boolean) {
  const { hash } = useLocation();
  useEffect(() => {
    if (!ready || !hash) return;
    const el = document.getElementById(decodeURIComponent(hash.slice(1)));
    if (!el) return;
    el.scrollIntoView?.({ block: "start", behavior: "smooth" });
    el.focus?.({ preventScroll: true });
  }, [ready, hash]);
}
