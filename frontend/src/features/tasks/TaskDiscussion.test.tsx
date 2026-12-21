import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskAttachment, TaskComment, TaskDetail } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { makeTask } from "./testData";

const AUTHOR = { id: 3, email: "rahul@example.com", full_name: "Rahul Sharma" };
const comment = (over: Partial<TaskComment> = {}): TaskComment => ({ id: 1, author: AUTHOR, body: "First note", kind: "COMMENT", created_at: "2026-10-05T12:12:00Z", ...over });
const attachment = (over: Partial<TaskAttachment> = {}): TaskAttachment => ({ id: 5, original_filename: "proof.png", size_bytes: 20, sha256: "x", uploaded_by: AUTHOR, created_at: "2026-10-05T12:12:00Z", ...over });

interface Seen { comments: string[]; uploads: string[]; deletes?: number[] }

// jsdom replaces the global FormData, but fetch stays Node's: Node 24 sends a jsdom FormData as the text
// "[object FormData]" and on Node 20 its file body never finishes streaming, so an MSW handler cannot read an
// upload. As in quotationAttachment.test.tsx, the upload POST is answered from the FormData the page hands to
// fetch (exactly what a browser sends as multipart); every other request still goes through MSW.
// MSW patches fetch when the server starts: take it per test (afterEach restores it, so spies never stack).
afterEach(() => { vi.restoreAllMocks(); });

/** One mocked task. `comments` / `attachments` are the live lists the handlers return. */
function serve(task: TaskDetail, state: { comments: TaskComment[]; attachments: TaskAttachment[]; postStatus?: number; postBody?: string; deleteStatus?: number }, seen: Seen) {
  server.use(
    signedInAs("Employee"),
    http.get("*/api/v1/tasks/1/", () => HttpResponse.json(task)),
    http.get("*/api/v1/tasks/1/comments/", () => HttpResponse.json(state.comments)),
    http.post("*/api/v1/tasks/1/comments/", async ({ request }) => {
      const { body } = (await request.json()) as { body: string };
      seen.comments.push(body);
      if (state.postStatus && state.postStatus !== 201) {
        return HttpResponse.json({ code: "validation_error", message: "Some fields are invalid.", fields: { body: ["This field is required."] } }, { status: state.postStatus });
      }
      const saved = comment({ id: state.comments.length + 1, body: state.postBody ?? body });
      state.comments.push(saved);
      return HttpResponse.json(saved, { status: 201 });
    }),
    http.get("*/api/v1/tasks/1/attachments/", () => HttpResponse.json(state.attachments)),
    http.delete("*/api/v1/tasks/1/attachments/:attachmentId/", ({ params }) => {
      if (state.deleteStatus && state.deleteStatus !== 204) {
        return HttpResponse.json({ code: "permission_denied", message: "You do not have permission to do this." }, { status: state.deleteStatus });
      }
      const id = Number(params.attachmentId);
      (seen.deletes ??= []).push(id);
      state.attachments = state.attachments.filter((a) => a.id !== id);
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("*/api/v1/tasks/assignees/", () => HttpResponse.json([])),
  );
  const realFetch = globalThis.fetch;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), window.location.origin);
    if (init?.method === "POST" && url.pathname === "/api/v1/tasks/1/attachments/" && init.body instanceof FormData) {
      const file = init.body.get("file") as File;
      seen.uploads.push(file.name);
      if (file.name.startsWith("bad")) {
        return HttpResponse.json({ code: "validation_error", message: "Some fields are invalid.", fields: { file: ["This file type is not allowed."] } }, { status: 400 });
      }
      const saved = attachment({ id: 100 + seen.uploads.length, original_filename: file.name });
      state.attachments.push(saved);
      return HttpResponse.json(saved, { status: 201 });
    }
    return realFetch(input, init);
  });
}

const box = async () => (await screen.findByLabelText(/Add a comment/, {}, { timeout: 5000 })) as HTMLTextAreaElement;

describe("Task comments", () => {
  it("Enter posts the comment, clears the box and shows the new comment and a success message", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [comment()], attachments: [] }, seen);
    renderApp("/tasks/1");
    expect(await screen.findByText("First note")).toBeInTheDocument();
    const field = await box();
    await userEvent.type(field, "Called the client{Enter}");
    expect(await screen.findByText("Called the client")).toBeInTheDocument();
    expect(seen.comments).toEqual(["Called the client"]);
    expect(field.value).toBe("");
    expect(await screen.findByRole("status")).toHaveTextContent("Comment posted.");
  });

  it("Shift+Enter adds a new line and posts nothing", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [] }, seen);
    renderApp("/tasks/1");
    const field = await box();
    await userEvent.type(field, "line one{Shift>}{Enter}{/Shift}line two");
    expect(field.value).toBe("line one\nline two");
    expect(seen.comments).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Post" }));
    await waitFor(() => expect(seen.comments).toEqual(["line one\nline two"]));
  });

  it("does not post an empty or blank comment", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [] }, seen);
    renderApp("/tasks/1");
    const field = await box();
    expect(screen.getByRole("button", { name: "Post" })).toBeDisabled();
    await userEvent.type(field, "   {Enter}");
    expect(seen.comments).toEqual([]);
  });

  it("a double Enter posts one comment", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [] }, seen);
    renderApp("/tasks/1");
    const field = await box();
    await userEvent.type(field, "Once only");
    fireEvent.keyDown(field, { key: "Enter" });
    fireEvent.keyDown(field, { key: "Enter" });
    await screen.findByText("Comment posted.");
    expect(seen.comments).toEqual(["Once only"]);
  });

  it("shows the server's refusal and keeps the typed text", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [], postStatus: 400 }, seen);
    renderApp("/tasks/1");
    const field = await box();
    await userEvent.type(field, "Will be refused{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("This field is required.");
    expect(field.value).toBe("Will be refused");
    expect(screen.queryByText("Comment posted.")).not.toBeInTheDocument();
  });

  it("tells a restricted (Digital Marketing) reader why their own comment shows as Not available", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask({ description: "Not available" }), { comments: [], attachments: [], postBody: "Not available" }, seen);
    renderApp("/tasks/1");
    const field = await box();
    await userEvent.type(field, "Done{Enter}");
    expect(await screen.findByRole("status")).toHaveTextContent("shows as “Not available” to you");
    expect(seen.comments).toEqual(["Done"]);
    expect((await screen.findAllByText(/cannot read typed text on tasks/)).length).toBeGreaterThan(0);
  });

  it("the comment box is absent when the task does not allow commenting", async () => {
    serve(makeTask({ allowed_actions: [] }), { comments: [comment()], attachments: [] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    expect(await screen.findByText("First note")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Add a comment/)).not.toBeInTheDocument();
  });
});

describe("Task description", () => {
  it("shows the real description to an authorised reader", async () => {
    serve(makeTask({ description: "Call the client about the SIP" }), { comments: [], attachments: [] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    expect(await screen.findByText("Call the client about the SIP")).toBeInTheDocument();
    expect(screen.queryByText(/cannot read typed text/)).not.toBeInTheDocument();
  });

  it("explains the server's placeholder instead of leaving an unexplained 'Not available'", async () => {
    serve(makeTask({ description: "Not available" }), { comments: [], attachments: [] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Description" }));
    expect(panel.getByText("Not available")).toBeInTheDocument();
    expect(panel.getByText(/cannot read typed text on tasks/)).toBeInTheDocument();
  });
});

describe("Task attachments", () => {
  it("previews PNG and JPG files, links every file, and gives other types a link only", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment(), attachment({ id: 6, original_filename: "photo.JPG" }), attachment({ id: 7, original_filename: "sheet.xlsx" })] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    const png = await panel.findByAltText("Preview of proof.png");
    expect(png).toHaveAttribute("src", "/api/v1/tasks/1/attachments/5/preview/");
    expect(panel.getByAltText("Preview of photo.JPG")).toBeInTheDocument();
    expect(panel.queryByAltText("Preview of sheet.xlsx")).not.toBeInTheDocument();
    for (const name of ["proof.png", "photo.JPG", "sheet.xlsx"]) expect(panel.getByRole("link", { name })).toBeInTheDocument();
    expect(panel.getByRole("link", { name: "proof.png" })).toHaveAttribute("href", "/api/v1/tasks/1/attachments/5/download/");
  });

  it("falls back to the download link when the file cannot be previewed", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment()] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    fireEvent.error(await panel.findByAltText("Preview of proof.png"));
    expect(await panel.findByText(/Preview unavailable/)).toBeInTheDocument();
    expect(panel.getByRole("link", { name: "proof.png" })).toBeInTheDocument();
  });

  it("never previews a hidden file name", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment({ original_filename: "Not available" })] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    expect(await panel.findByRole("link", { name: "Not available" })).toBeInTheDocument();
    expect(panel.queryByRole("img")).not.toBeInTheDocument();
  });

  it("a chosen file can be removed before anything is uploaded", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [] }, seen);
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    const input = (await panel.findByText("Attach file")).closest("label")!.querySelector("input")!;
    await userEvent.upload(input, [new File(["a"], "wrong.png", { type: "image/png" }), new File(["b"], "right.pdf", { type: "application/pdf" })]);
    const ready = within(await panel.findByRole("list", { name: "Files ready to upload" }));
    expect(ready.getAllByRole("listitem")).toHaveLength(2);
    await userEvent.click(ready.getByRole("button", { name: "Remove wrong.png" }));
    expect(ready.getAllByRole("listitem")).toHaveLength(1);
    expect(seen.uploads).toEqual([]); // nothing was sent
    await userEvent.click(panel.getByRole("button", { name: "Upload 1 file" }));
    expect(await panel.findByText("File uploaded.")).toBeInTheDocument();
    expect(seen.uploads).toEqual(["right.pdf"]);
    expect(await panel.findByRole("link", { name: "right.pdf" })).toBeInTheDocument();
  });

  it("a refused file stays in the list with the reason while the accepted one is uploaded", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [] }, seen);
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    const input = (await panel.findByText("Attach file")).closest("label")!.querySelector("input")!;
    await userEvent.upload(input, [new File(["a"], "good.pdf"), new File(["b"], "bad.pdf")]);
    await userEvent.click(await panel.findByRole("button", { name: "Upload 2 files" }));
    expect(await panel.findByRole("alert")).toHaveTextContent("bad.pdf: Some fields are invalid. This file type is not allowed.");
    const ready = within(panel.getByRole("list", { name: "Files ready to upload" }));
    expect(ready.getAllByRole("listitem")).toHaveLength(1);
    expect(ready.getByText("bad.pdf")).toBeInTheDocument();
    expect(seen.uploads).toEqual(["good.pdf", "bad.pdf"]);
    await userEvent.click(ready.getByRole("button", { name: "Remove bad.pdf" }));
    expect(panel.queryByRole("list", { name: "Files ready to upload" })).not.toBeInTheDocument();
  });

  it("offers no deletion on a file the server does not mark as the reader's own", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment()] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    await panel.findByRole("link", { name: "proof.png" });
    expect(panel.queryByRole("button", { name: /^delete/i })).not.toBeInTheDocument();
  });

  it("the uploader deletes only that file after confirming, and the list refreshes", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [attachment({ can_delete: true }), attachment({ id: 6, original_filename: "keep.pdf" })] }, seen);
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    await panel.findByRole("link", { name: "keep.pdf" });
    expect(panel.getAllByRole("button", { name: /^delete/i })).toHaveLength(1); // only the own file
    await userEvent.click(panel.getByRole("button", { name: "Delete proof.png" }));
    expect(seen.deletes).toBeUndefined(); // nothing is sent until confirmed
    await userEvent.click(panel.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(seen.deletes).toEqual([5]));
    await waitFor(() => expect(panel.queryByRole("link", { name: "proof.png" })).not.toBeInTheDocument());
    expect(panel.getByRole("link", { name: "keep.pdf" })).toBeInTheDocument();
  });

  it("an ordinary file of the uploader shows Delete; the uploader's completion-evidence file (can_delete false) does not", async () => {
    serve(
      makeTask(),
      { comments: [], attachments: [attachment({ can_delete: true }), attachment({ id: 7, original_filename: "evidence.png", can_delete: false })] },
      { comments: [], uploads: [] },
    );
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    await panel.findByRole("link", { name: "evidence.png" });
    expect(panel.getByRole("button", { name: "Delete proof.png" })).toBeInTheDocument();
    expect(panel.queryByRole("button", { name: "Delete evidence.png" })).not.toBeInTheDocument();
    expect(panel.getAllByRole("button", { name: /^delete/i })).toHaveLength(1);
  });

  it("cancelling the confirmation deletes nothing", async () => {
    const seen: Seen = { comments: [], uploads: [] };
    serve(makeTask(), { comments: [], attachments: [attachment({ can_delete: true })] }, seen);
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    await userEvent.click(await panel.findByRole("button", { name: "Delete proof.png" }));
    await userEvent.click(panel.getByRole("button", { name: "Cancel" }));
    expect(seen.deletes).toBeUndefined();
    expect(panel.getByRole("button", { name: "Delete proof.png" })).toBeInTheDocument();
  });

  it("a refused deletion shows the server's message and keeps the file", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment({ can_delete: true })], deleteStatus: 403 }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    await userEvent.click(await panel.findByRole("button", { name: "Delete proof.png" }));
    await userEvent.click(panel.getByRole("button", { name: "Yes, delete" }));
    expect(await panel.findByRole("alert")).toHaveTextContent("You do not have permission to do this.");
    expect(panel.getByRole("link", { name: "proof.png" })).toBeInTheDocument();
  });

  it("an image preview is loaded from the preview URL, never from the download URL", async () => {
    serve(makeTask(), { comments: [], attachments: [attachment()] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    const image = await panel.findByRole("img", { name: "Preview of proof.png" });
    expect(image.getAttribute("src")).toBe("/api/v1/tasks/1/attachments/5/preview/");
  });

  it("no upload controls without the attach permission", async () => {
    serve(makeTask({ allowed_actions: ["comment"] }), { comments: [], attachments: [] }, { comments: [], uploads: [] });
    renderApp("/tasks/1");
    const panel = within(await screen.findByRole("region", { name: "Attachments" }));
    expect(await panel.findByText("No attachments.")).toBeInTheDocument();
    expect(panel.queryByText("Attach file")).not.toBeInTheDocument();
  });
});
