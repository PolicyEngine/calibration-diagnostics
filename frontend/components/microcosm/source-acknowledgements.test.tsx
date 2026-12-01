import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { SourceAcknowledgements } from "./source-acknowledgements";

test("each acknowledgement renders once under one heading", () => {
  const markup = renderToStaticMarkup(
    createElement(SourceAcknowledgements, {
      texts: ["EUROMOD figures here come from the published EUROMOD Country Reports.", "Another."],
    }),
  );
  expect(markup).toContain('aria-label="Acknowledgement"');
  expect(markup.match(/>Acknowledgement</g)).toHaveLength(1);
  expect(
    markup.match(/EUROMOD figures here come from the published EUROMOD Country Reports\./g),
  ).toHaveLength(1);
  expect(markup).toContain("Another.");
});

test("a page whose sources carry no acknowledgement renders nothing", () => {
  expect(renderToStaticMarkup(createElement(SourceAcknowledgements, { texts: [] }))).toBe("");
});
