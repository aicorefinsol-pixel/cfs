import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const emp = { id: 8, full_name: "Rhea RM" };
const quote = (over: Record<string, unknown> = {}) => ({
  id: 1, version_no: 1, insurer: "HDFC", insurance_type: "Term", premium: "40000", details: "", evidence_ref: "", revision_reason: "",
  prepared_at: "2026-12-09T05:00:00Z", prepared_by: "Ina", decision: "PENDING", decided_at: null, decision_note: "", ...over,
});
const workspace = (quotations: unknown[]) => ({
  id: 5, version: 3, business_transactions: [], insurance_record: null, credit: null,
  info: { stage: "CONTACTED", status: "IN_PROGRESS", name: "Meera Shah" },
  lead: { lead_no: "LD-000005", origin: "LEADS", assigned_rm: emp, existing_client: null, parent: null, requests: [], slas: [], work_credits: [],
    role_of_viewer: "processor", journey: null, workflow: "INS_V2", abilities: { can_prepare_quotation: true }, quotations, payment: null },
});

describe("Quotation Working: the quotation file is a real, mandatory attachment", () => {
  beforeEach(() => sessionStorage.clear());

  function serve(quotations: unknown[], posts: FormData[] = []) {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(workspace(quotations))),
      http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
      http.post("*/api/v1/lead-management/5/quotations/", async ({ request }) => { posts.push(await request.formData()); return HttpResponse.json({}); }));
  }

  it("has a file input instead of the evidence reference text box", async () => {
    serve([]);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Prepare quotation" });
    expect(screen.getByTestId("file-file")).toHaveAttribute("type", "file");
    expect(screen.queryByLabelText("Evidence reference")).not.toBeInTheDocument();
  });

  it("refuses to submit without a file and sends nothing to the server", async () => {
    const posts: FormData[] = [];
    serve([], posts);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Prepare quotation" });
    await userEvent.type(screen.getByLabelText(/Insurer/), "HDFC Life");
    await userEvent.type(screen.getByLabelText(/Premium/), "42000");
    await userEvent.click(screen.getByRole("button", { name: "Save quotation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Attach the file.");
    expect(posts).toHaveLength(0);
  });

  it("refuses a file of the wrong type, and sends a valid file as multipart", async () => {
    const posts: FormData[] = [];
    serve([], posts);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Prepare quotation" });
    await userEvent.type(screen.getByLabelText(/Insurer/), "HDFC Life");
    await userEvent.type(screen.getByLabelText(/Premium/), "42000");
    await userEvent.upload(screen.getByTestId("file-file"), new File(["x"], "quote.exe"), { applyAccept: false });
    await userEvent.click(screen.getByRole("button", { name: "Save quotation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Use a PDF, PNG, JPG, XLSX or EML file.");
    expect(posts).toHaveLength(0);
    await userEvent.upload(screen.getByTestId("file-file"), new File(["%PDF-1.4 test"], "quote.pdf", { type: "application/pdf" }));
    await userEvent.click(screen.getByRole("button", { name: "Save quotation" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    const sent = posts[0];
    expect((sent.get("file") as File).name).toBe("quote.pdf");
    expect(sent.get("insurer")).toBe("HDFC Life");
    expect(sent.get("version")).toBe("3");
  });

  it("shows a download link for a quotation file and still renders an old quotation without one", async () => {
    serve([
      quote({ id: 1, attachment: { id: 9, filename: "HDFC-term.pdf", size_bytes: 1200, sha256: "a".repeat(64), uploaded_at: "2026-12-09T05:00:00Z" } }),
      quote({ id: 2, version_no: 2, evidence_ref: "legacy-ref-77", attachment: null }),
    ]);
    renderApp("/business-leads/5");
    const link = await screen.findByRole("link", { name: "HDFC-term.pdf" });
    expect(link).toHaveAttribute("href", "/api/v1/lead-management/5/quotations/1/attachment/");
    expect(screen.getByText("legacy-ref-77")).toBeInTheDocument();
  });
});
