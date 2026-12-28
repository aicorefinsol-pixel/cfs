import { Stack } from "@mui/material";

import { ClosureQueue } from "./ClosureMarketing";

/**
 * Admin Panel > Approvals > Pending Not Interested requests. This is the same ClosureQueue list that sits on the
 * Leads page (same query, same lead links); it is only given its own address so it can be a tab. Nothing about the
 * requests or how they are decided changes: "Review" still opens the lead.
 */
export function ClosureQueuePage() {
  return (
    <Stack spacing={2}>
      <ClosureQueue />
    </Stack>
  );
}
