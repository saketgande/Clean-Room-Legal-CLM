import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { HttpError } from "@/lib/api";
import { SearchSimilarModal } from "./_search-similar-modal";

const h = vi.hoisted(() => ({
  notify: vi.fn(),
  trademarksApi: { searchSimilar: vi.fn(), revealWebResults: vi.fn(), explainConflict: vi.fn() },
}));
vi.mock("@/lib/endpoints", () => ({ trademarksApi: h.trademarksApi }));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: h.notify }) }));

function searchResponse(hiddenIdx: number[], extra: Record<string, unknown> = {}) {
  const results: Record<string, unknown>[] = [
    { title: "Visible title", url: "https://v.example", snippet: "visible snippet", relevance: "low" },
    ...hiddenIdx.map((index) => ({ hidden: true, index, reason: "offensive_language" })),
  ];
  return {
    query_id: "q1",
    summary: { high_risk_count: 0, medium_risk_count: 0, low_risk_count: 0, recommendation: "clear_to_proceed" },
    sources: {
      web_search: { status: "complete", results, hidden_count: hiddenIdx.length, ...extra },
    },
  };
}

const request = { trademark_name: "Acme" } as never;

async function mount(resp: ReturnType<typeof searchResponse>) {
  h.trademarksApi.searchSimilar.mockResolvedValue(resp);
  render(<SearchSimilarModal request={request} onClose={() => {}} onAcknowledge={() => {}} />);
  await screen.findAllByText("Visible title");
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("web result masking", () => {
  it("renders a placeholder without any title or snippet text", async () => {
    await mount(searchResponse([1]));
    expect(screen.getByText("This result may contain offensive language")).toBeTruthy();
    expect(screen.getByText("1 result hidden")).toBeTruthy();
    expect(screen.queryByText("secret title")).toBeNull();
  });

  it("shows no hidden notice when nothing is hidden", async () => {
    await mount(searchResponse([]));
    expect(screen.queryByText(/hidden/)).toBeNull();
    expect(screen.queryByText("View")).toBeNull();
  });

  it("shows a screening-failed warning", async () => {
    await mount(searchResponse([], { screening_failed: true }));
    expect(screen.getByText("These results could not be screened and are hidden.")).toBeTruthy();
  });

  it("View reveals one result and Hide returns it to the placeholder without an API call", async () => {
    await mount(searchResponse([1]));
    h.trademarksApi.revealWebResults.mockResolvedValue({
      query_id: "q1",
      results: [{ index: 1, title: "secret title", url: "https://s.example", snippet: "secret snippet" }],
    });
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByText("secret title")).toBeTruthy();
    expect(h.trademarksApi.revealWebResults).toHaveBeenCalledWith("q1", [1]);
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(screen.queryByText("secret title")).toBeNull();
    expect(screen.getByText("This result may contain offensive language")).toBeTruthy();
    expect(h.trademarksApi.revealWebResults).toHaveBeenCalledTimes(1);
  });

  it("View all reveals every hidden result", async () => {
    await mount(searchResponse([1, 2]));
    expect(screen.getByText("2 results hidden")).toBeTruthy();
    h.trademarksApi.revealWebResults.mockResolvedValue({
      query_id: "q1",
      results: [
        { index: 1, title: "first secret", url: "u1", snippet: "s1" },
        { index: 2, title: "second secret", url: "u2", snippet: "s2" },
      ],
    });
    fireEvent.click(screen.getByRole("button", { name: "View all" }));
    expect(await screen.findByText("second secret")).toBeTruthy();
    expect(screen.getByText("first secret")).toBeTruthy();
    expect(h.trademarksApi.revealWebResults).toHaveBeenCalledWith("q1", null);
  });

  it("shows the no-longer-available message on 404", async () => {
    await mount(searchResponse([1]));
    h.trademarksApi.revealWebResults.mockRejectedValue(new HttpError(404, "gone"));
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    await waitFor(() =>
      expect(screen.getByText("This result is no longer available. Run the search again.")).toBeTruthy(),
    );
    expect(h.trademarksApi.revealWebResults).toHaveBeenCalledTimes(1);
  });
});
