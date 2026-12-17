import { Chip } from "@mui/material";

import type { ProspectStatus } from "../../api/types";
import { PROSPECT_STATUS_LABEL } from "./labels";

export function ProspectStatusChip({ status }: { status: ProspectStatus }) {
  const color = status === "CONVERTED" ? "success" : status === "NOT_INTERESTED" ? "default" : status === "ON_HOLD" ? "warning" : "primary";
  return <Chip size="small" color={color} variant={status === "NEW" ? "outlined" : "filled"} label={PROSPECT_STATUS_LABEL[status]} />;
}
