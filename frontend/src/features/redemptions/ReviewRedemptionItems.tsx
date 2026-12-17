/** Package 8: the redemption items a portfolio review answers, inside the existing review page.
 * The RM declares each item with its evidence reference while the round is a draft; a submitted
 * round is read-only (an Admin sees what was declared). A declaration never closes anything: an
 * item is covered only when an Admin accepts the review and the round was submitted after the
 * redemption was verified. The server decides everything; this only shows its answer. */
import { Alert, Box, Button, Chip, Paper, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import type { ReviewRedemptionItem } from "./portfolioApi";
import { inr, PRODUCT_LABEL } from "./labels";
import { moduleOff } from "./queries";
import { useDeclare, useReviewItems } from "./portfolioQueries";

const STATUS_LABEL = { PENDING: "Pending", COVERED: "Covered", VOIDED: "Voided" } as const;
const STATUS_COLOR = { PENDING: "warning", COVERED: "success", VOIDED: "default" } as const;

function Row({ item, editable, reviewId }: { item: ReviewRedemptionItem; editable: boolean; reviewId: number }) {
  const { declare, withdraw } = useDeclare(reviewId);
  const [evidence, setEvidence] = useState(item.evidence_reference);
  const [checked, setChecked] = useState(false);
  const missing = checked && !evidence.trim() ? "The evidence reference is required." : undefined;
  const serverError = declare.error instanceof ApiError ? Object.entries(declare.error.fields).map(([, m]) => m.join(" ")).join(" ") : "";
  const send = () => {
    setChecked(true);
    if (!evidence.trim()) return;
    declare.mutate({ item: item.id, evidence: evidence.trim() });
  };
  return (
    <Box component="li" sx={{ listStyle: "none", border: 1, borderColor: "divider", borderRadius: 1, p: 1.5 }}>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1.5} sx={{ alignItems: { md: "center" } }}>
        <Box sx={{ flex: 1 }}>
          <Typography><strong>{inr(item.amount)}</strong> · {PRODUCT_LABEL[item.product_category] ?? item.product_category} · executed {formatBusinessDate(item.execution_date)}</Typography>
          <Typography variant="body2" color="text.secondary">Reference {item.reference}{item.kind === "CORRECTION" ? " · correction after a voided redemption" : ""}</Typography>
        </Box>
        <Chip size="small" variant="outlined" color={STATUS_COLOR[item.status]} label={STATUS_LABEL[item.status]} />
        {item.declared && <Chip size="small" color="info" label="Declared on this round" />}
      </Stack>
      {editable ? (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mt: 1.5 }}>
          <TextField size="small" label="Evidence reference" required value={evidence} onChange={(e) => setEvidence(e.target.value)} sx={{ flex: 1 }}
            error={!!(missing || serverError)} helperText={missing ?? (serverError || "Statement, CAS, e-mail, call note…")} />
          <Button variant={item.declared ? "outlined" : "contained"} disabled={declare.isPending} onClick={send}>
            {item.declared ? "Update declaration" : "Declare"}
          </Button>
          {item.declared && <Button variant="outlined" color="inherit" disabled={withdraw.isPending} onClick={() => withdraw.mutate(item.id)}>Withdraw</Button>}
        </Stack>
      ) : item.declared && <Typography variant="body2" sx={{ mt: 1 }}>Evidence: {item.evidence_reference}</Typography>}
      {withdraw.isError && <ApiErrorAlert error={withdraw.error} />}
      {declare.isError && !serverError && <ApiErrorAlert error={declare.error} />}
    </Box>
  );
}

export function ReviewRedemptionItems({ reviewId, isCorrection }: { reviewId: number; isCorrection: boolean }) {
  const state = useReviewItems(reviewId);
  if (state.isPending || moduleOff(state.error)) return null;
  if (state.isError) return <ApiErrorAlert error={state.error} />;
  const { items, can_declare: editable } = state.data;
  if (items.length === 0) return null;
  const declared = items.filter((i) => i.declared).length;
  return (
    <Paper component="section" aria-label="Redemption portfolio updates" sx={{ p: 2 }}>
      <Typography variant="h3" component="h2">Redemption portfolio updates</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        {editable
          ? "Declare the redemptions this review answers, each with an evidence reference. Declaring does not close anything: an item is covered only when an Admin accepts this review, and only if the review was submitted after the redemption was verified."
          : "The redemptions this round declares, with the evidence given. An item is covered only when an Admin accepts the review."}
      </Typography>
      {editable && isCorrection && declared === 0 && (
        <Alert severity="warning" sx={{ mb: 1 }}>This is a correction round. Declarations from the earlier round do not carry over: declare the items again.</Alert>
      )}
      <Stack component="ul" spacing={1} sx={{ p: 0, m: 0 }} aria-label="Redemption items">
        {items.map((item) => <Row key={`${item.id}:${item.declared}:${item.evidence_reference}`} item={item} editable={editable} reviewId={reviewId} />)}
      </Stack>
    </Paper>
  );
}
