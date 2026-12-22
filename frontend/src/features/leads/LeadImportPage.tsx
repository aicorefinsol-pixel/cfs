import { Alert, Box, Button, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";

import { leadsApi } from "../../api/endpoints";
import type { LeadImportResult } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";

const STATUS_LABEL: Record<string, string> = {
  OK: "Will be imported", ERROR: "Error", DUPLICATE_IN_FILE: "Duplicate in this file",
  DUPLICATE_EXISTING: "Phone already belongs to a lead",
};

/** DME: preview a CSV / Excel file, then import every valid row in one go (all or nothing). */
export function LeadImportPage() {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<LeadImportResult | null>(null);
  const [done, setDone] = useState<LeadImportResult | null>(null);
  const check = useMutation({ mutationFn: (f: File) => leadsApi.importPreview(f), onSuccess: (r) => { setPreview(r); setDone(null); } });
  const commit = useMutation({
    mutationFn: (f: File) => leadsApi.importCommit(f),
    onSuccess: async (r) => { setDone(r); setPreview(null); await qc.invalidateQueries({ queryKey: ["leads", "list"] }); },
  });
  const onFile = (event: ChangeEvent<HTMLInputElement>) => {
    const chosen = event.target.files?.[0] ?? null;
    event.target.value = "";
    setFile(chosen); setPreview(null); setDone(null);
    if (chosen) check.mutate(chosen);
  };
  const valid = preview?.counts.OK ?? 0;
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">Import leads</Typography>
        <Typography color="text.secondary">
          Upload a .csv or .xlsx file with the columns Name, Mobile, Organization Name and Source (optional: Email, City, Product, Campaign,
          Received, Remarks). Nothing is saved until you confirm; duplicates and rows with errors are never imported.
        </Typography>
      </Box>
      <Box>
        <Button component="label" variant="outlined" disabled={check.isPending || commit.isPending}>
          Choose file
          <input hidden type="file" accept=".csv,.xlsx" aria-label="Lead file" onChange={onFile} />
        </Button>
        {file && <Typography component="span" sx={{ ml: 1 }}>{file.name}</Typography>}
      </Box>
      <ApiErrorAlert error={check.error ?? commit.error} />
      {done && (
        <Alert severity="success" role="status">
          Imported {done.created?.length ?? 0} lead(s): {(done.created ?? []).map((c) => c.ref).join(", ") || "none"}.
        </Alert>
      )}
      {preview && (
        <>
          <Stack direction="row" spacing={1} aria-label="Import summary">
            {Object.entries(preview.counts).map(([k, v]) => <Chip key={k} label={`${STATUS_LABEL[k] ?? k}: ${v}`} color={k === "OK" ? "success" : "default"} />)}
          </Stack>
          <Table size="small" aria-label="Import preview">
            <TableHead><TableRow><TableCell>Row</TableCell><TableCell>Name</TableCell><TableCell>Result</TableCell><TableCell>Details</TableCell></TableRow></TableHead>
            <TableBody>
              {preview.rows.map((r) => (
                <TableRow key={r.row}>
                  <TableCell>{r.row}</TableCell><TableCell>{r.name}</TableCell>
                  <TableCell>{STATUS_LABEL[r.status] ?? r.status}</TableCell>
                  <TableCell>{r.errors.join(" ")}{r.duplicate_of ? `Matches ${r.duplicate_of}` : ""}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Box>
            <Button variant="contained" disabled={!file || valid === 0 || commit.isPending} onClick={() => file && commit.mutate(file)}>
              Import {valid} valid lead(s)
            </Button>
          </Box>
        </>
      )}
    </Stack>
  );
}
