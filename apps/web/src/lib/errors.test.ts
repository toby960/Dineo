import { describe, expect, it } from "vitest";
import { ApiError } from "./api/client";
import { staffError, validationMessage } from "./errors";

const v = (loc: unknown[], type: string, msg: string) => new ApiError(422, "VALIDATION_FAILED", "Request validation failed", [{ loc, type, msg }]);

describe("staffError for validation failures", () => {
  it("maps pydantic errors to plain field messages", () => {
    expect(staffError(v(["body", "name"], "string_too_long", "String should have at most 160 characters"))).toBe(
      "Name is too long (max 160 characters).",
    );
    expect(staffError(v(["body", "capacity"], "less_than_equal", "Input should be less than or equal to 100"))).toBe(
      "Capacity must be at most 100.",
    );
    expect(staffError(v(["body", "label"], "string_pattern_mismatch", "String should match pattern '^[A-Za-z0-9]…'"))).toBe(
      "Label has characters that aren't allowed.",
    );
    expect(staffError(v(["body", "price_minor"], "greater_than_equal", "Input should be greater than or equal to 0"))).toBe(
      "Price must be at least 0.",
    );
    expect(staffError(v(["body", "customer_cancel_window_seconds"], "int_parsing", "x"))).toBe(
      "Customer cancel window seconds must be a whole number.",
    );
  });

  it("explains an unknown timezone without the server's raw text", () => {
    const text = staffError(v(["body", "timezone"], "value_error", "Value error, unknown timezone Mars/Olympus"));
    expect(text).toBe("Timezone isn't recognised. Use a name like Europe/London or America/New_York.");
    expect(text).not.toMatch(/Value error/);
  });

  it("never shows a regex or raw technical text", () => {
    const text = staffError(v(["body", "label"], "string_pattern_mismatch", "String should match pattern '^[A-Za-z0-9][A-Za-z0-9 _\\-./#]{0,39}$'"));
    expect(text).not.toMatch(/pattern|\^|\$|body\./);
  });

  it("falls back to a generic message", () => {
    expect(validationMessage([])).toBe("Please check the highlighted fields.");
    expect(staffError(v(["body"], "something_new", "?"))).toBe("Please check the highlighted fields.");
  });

  it("keeps the other mappings", () => {
    expect(staffError(new ApiError(403, "FORBIDDEN", "Missing permission"))).toBe("You don't have permission to do that.");
    expect(staffError(new ApiError(409, "TABLE_LABEL_TAKEN", "A table labelled 'T1' already exists"))).toBe(
      "A table labelled 'T1' already exists",
    );
  });
});
