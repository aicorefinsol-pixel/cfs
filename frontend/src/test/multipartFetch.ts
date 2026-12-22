/** Test helper for multipart uploads (21 Dec 2026), the pattern first used in
 * leadHub/quotationAttachment.test.tsx.
 *
 * jsdom replaces the global FormData, but fetch/Request stay Node's and send a jsdom FormData as the
 * text "[object FormData]", so an MSW handler calling request.formData() never sees the file. The page
 * hands the FormData itself to fetch (a browser sends exactly that object as multipart), so this spy
 * captures it for ONE method + path and answers it; every other request, including other uploads, still
 * goes to the real fetch and MSW. Production apiUpload() is not touched. Restore with
 * vi.restoreAllMocks() (the caller's afterEach). */
import { vi } from "vitest";

export type MultipartResponder = (form: FormData) => Response | Promise<Response>;

export function interceptMultipart(path: string, respond: MultipartResponder, method = "POST") {
  const realFetch = globalThis.fetch;
  return vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), window.location.origin);
    if ((init?.method ?? "GET").toUpperCase() === method && url.pathname === path && init?.body instanceof FormData) {
      return Promise.resolve(respond(init.body));
    }
    return realFetch(input, init);
  });
}

/** Reads an uploaded File's text. jsdom's File has no `.text()`, so there it goes through FileReader; a runtime whose
 * File does have `.text()` (Node, browsers, the Bun stand-in) uses it, because its File is not a jsdom Blob. */
export function readFileText(file: Blob): Promise<string> {
  if (typeof (file as Blob & { text?: unknown }).text === "function") return file.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(file);
  });
}
