/** Old business entry points keep working but now land on the one Business Leads experience. */
import { Alert, Stack } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Navigate, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ProspectDetailPage } from "../insurance/ProspectDetailPage";
import { leadHubApi } from "./leadHubApi";

/** /sourcing/:id and /lead-hub/:id -> the same lead in Business Leads. */
export function ToBusinessLead() {
  const { id } = useParams();
  return <Navigate to={`/business-leads/${id}`} replace />;
}

/** /insurance/prospects/:id -> the canonical lead that owns that Insurance prospect. A prospect created before
 * Business Leads existed has no lead; its record is still shown (read and work), never lost. */
export function InsuranceProspectToLead() {
  const id = Number(useParams().id);
  const q = useQuery({ queryKey: ["leadhub", "by-ins-prospect", id], queryFn: () => leadHubApi.byInsuranceProspect(id), retry: false });
  if (q.isPending) return null;
  if (q.data) return <Navigate to={`/business-leads/${q.data.id}`} replace />;
  if (q.error instanceof ApiError && q.error.status !== 404) return <Stack><Alert severity="error">{q.error.message}</Alert></Stack>;
  return <ProspectDetailPage />;
}
