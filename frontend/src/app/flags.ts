/** Build-time feature flags (Vite env). Each reads the env at call time so tests can stub it. */

/** N6 (27 Oct 2026; decision register N6-1): the RM Daily Action Center cards on Home. OFF unless
 * the build sets VITE_ACTION_CENTER=true; the backend has its own flag (ACTION_CENTER_ENABLED). */
export function actionCenterEnabled(): boolean {
  return import.meta.env.VITE_ACTION_CENTER === "true";
}
