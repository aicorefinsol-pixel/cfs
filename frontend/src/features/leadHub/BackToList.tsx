import { Button } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

import { useReturnTarget, type LeadKind } from "./returnTo";

/** Back from a lead page to where the user came from: the RM Workspace (exactly as it was) or the page's own list. */
export function BackToList({ label, kind = "business" }: { label?: string; kind?: LeadKind }) {
  const r = useReturnTarget(kind);
  return <Button component={RouterLink} to={r.to} sx={{ alignSelf: "flex-start" }}>{label ?? r.label}</Button>;
}
