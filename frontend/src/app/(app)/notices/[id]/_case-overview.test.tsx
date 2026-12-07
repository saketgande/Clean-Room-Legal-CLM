import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { KeyDatesTable } from "./_case-overview";
import type { KeyDate } from "@/lib/types";

const kd = (key: KeyDate["key"], label: string, value: string | null, source: string | null, note: string | null = null): KeyDate =>
  ({ key, label, value, at: null, source, note });
const dates = [
  kd("next_hearing", "Next hearing", "2999-12-09", "Court record"),
  kd("previous_hearing", "Previous hearing", null, null, "Not in the court record yet"),
  kd("case_filed", "Case filed", "2026-11-20", "Court record"),
  kd("notice_issued", "Notice issued", null, null, "No paper notice yet"),
  kd("notice_received", "Notice received", null, null, "No paper notice yet"),
  kd("reply_due", "Reply due", null, null, "No deadline"),
  kd("court_retrieved", "Court record retrieved", null, "eCourtsIndia"),
];

describe("KeyDatesTable", () => {
  it("lists the seven dates in order, Unavailable with its note when missing, each with a source", () => {
    render(<KeyDatesTable dates={dates} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.querySelector("td")!.textContent)).toEqual([
      "Next hearing", "Previous hearing", "Case filed", "Notice issued", "Notice received", "Reply due", "Court record retrieved",
    ]);
    expect(rows[0].textContent).toContain("Court record");
    expect(rows[1].textContent).toContain("Unavailable");
    expect(rows[1].textContent).toContain("Not in the court record yet");
    expect(rows[4].textContent).toContain("No paper notice yet");
  });
});
