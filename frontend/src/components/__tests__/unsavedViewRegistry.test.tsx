import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  clearShellViewDiscardConfirmation,
  isShellViewDiscardConfirmed,
  markShellViewDiscardConfirmed,
  useUnsavedViewGuard,
  useUnsavedViews,
} from "../unsavedViewRegistry";

function GuardProbe({ dirty, blocked }: { dirty: boolean; blocked: boolean }) {
  useUnsavedViewGuard(dirty, blocked);
  return null;
}

function SummaryProbe() {
  const views = useUnsavedViews();
  return (
    <>
      <span data-testid="unsaved-dirty">{String(views.dirty)}</span>
      <span data-testid="unsaved-blocked">{String(views.blocked)}</span>
    </>
  );
}

describe("unsavedViewRegistry", () => {
  afterEach(() => {
    clearShellViewDiscardConfirmation();
  });

  it("ignores clean guards", () => {
    render(
      <>
        <GuardProbe dirty={false} blocked={false} />
        <SummaryProbe />
      </>,
    );

    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("false");
    expect(screen.getByTestId("unsaved-blocked")).toHaveTextContent("false");
  });

  it("reports dirty without blocked for a discardable draft", () => {
    render(
      <>
        <GuardProbe dirty={true} blocked={false} />
        <SummaryProbe />
      </>,
    );

    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("true");
    expect(screen.getByTestId("unsaved-blocked")).toHaveTextContent("false");
  });

  it("reports blocked when a dirty guard cannot be discarded", () => {
    render(
      <>
        <GuardProbe dirty={false} blocked={true} />
        <GuardProbe dirty={true} blocked={true} />
        <SummaryProbe />
      </>,
    );

    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("true");
    expect(screen.getByTestId("unsaved-blocked")).toHaveTextContent("true");
  });

  it("forgets guards when they unmount or stop being dirty", () => {
    const first = render(
      <>
        <GuardProbe dirty={true} blocked={false} />
        <SummaryProbe />
      </>,
    );
    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("true");

    first.rerender(
      <>
        <GuardProbe dirty={false} blocked={false} />
        <SummaryProbe />
      </>,
    );
    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("false");

    first.unmount();
    render(<SummaryProbe />);
    expect(screen.getByTestId("unsaved-dirty")).toHaveTextContent("false");
    expect(screen.getByTestId("unsaved-blocked")).toHaveTextContent("false");
  });

  it("tracks the shell-confirmed discard for page route guards", () => {
    expect(isShellViewDiscardConfirmed()).toBe(false);

    markShellViewDiscardConfirmed();
    expect(isShellViewDiscardConfirmed()).toBe(true);

    clearShellViewDiscardConfirmation();
    expect(isShellViewDiscardConfirmed()).toBe(false);
  });
});