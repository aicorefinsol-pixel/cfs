import { Box, CircularProgress } from "@mui/material";
import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { useAuth } from "../../app/AuthProvider";

/** Insurance pages open only when the server reports all four access conditions
 * (Me.insurance_access). Holding the Insurance role is not enough. The API enforces the same. */
export function InsuranceRoute({ children }: { children: ReactNode }) {
  const { user, isLoading } = useAuth();
  const location = useLocation();
  if (isLoading) return <Box sx={{ display: "grid", placeItems: "center", minHeight: "40vh" }}><CircularProgress aria-label="Loading" /></Box>;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (user.insurance_access !== true) return <Navigate to="/403" replace />;
  return <>{children}</>;
}
