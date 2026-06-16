import { describe, expect, it } from "vitest";
import { problemMessage } from "@/lib/api/problem";

describe("problemMessage", () => {
  it("reads an AppError problem body's message", () => {
    expect(problemMessage({ code: "invalid_input", message: "no_active_connection" })).toBe(
      "no_active_connection",
    );
  });
  it("joins FastAPI validation detail entries", () => {
    expect(
      problemMessage({
        detail: [
          { loc: ["body", "folder_id"], msg: "field required", type: "missing" },
          { loc: ["body", "name"], msg: "field required", type: "missing" },
        ],
      }),
    ).toBe("field required; field required");
  });
  it("falls back for empty/garbage values", () => {
    expect(problemMessage(null)).toBe("Something went wrong. Please try again.");
    expect(problemMessage({})).toBe("Something went wrong. Please try again.");
    expect(problemMessage({}, "Couldn’t load folders.")).toBe("Couldn’t load folders.");
  });
  it("unwraps a thrown Error and a bare string", () => {
    expect(problemMessage(new Error("boom"))).toBe("boom");
    expect(problemMessage("plain message")).toBe("plain message");
  });
});
